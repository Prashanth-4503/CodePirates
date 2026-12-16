import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api import google_login, intelligence, notifications, runner, store
from api.catalog import TEMPLATES
from api.circuit_management import published_questions
from api.main import app
from api.provision_admin import issue_admin_invitation
from test_placement import iso, xlsx


def evaluate_fixture(code, adapter, cases, language):
    intact = adapter == runner.initial_adapter(language)
    return [{**case, "passed": intact, "actual": case["expected"], "error": None} for case in cases]


class ClientTrainingTests(unittest.TestCase):
    password = "Training-tests-only-123"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.multiple(store, SQLITE_PATH=Path(directory.name) / "test.sqlite", DATABASE_URL="")
        database.start()
        self.addCleanup(database.stop)
        env = patch.dict(os.environ, {
            "PROOFLOOP_PROXY_TOKEN": "",
            "PROOFLOOP_OPERATOR_ACCOUNT_ID": "",
            "GOOGLE_CLIENT_ID": "tests.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET": "tests-only",
            "PROOFLOOP_APP_ORIGIN": "https://proofloop.example",
            "RESEND_API_KEY": "",
            "RESEND_FROM": "",
            "BREVO_API_KEY": "",
            "BREVO_FROM": "",
        })
        env.start()
        self.addCleanup(env.stop)
        store.initialize()

    def client(self):
        client = TestClient(app, base_url="https://proofloop.example")
        self.addCleanup(client.close)
        return client

    def signup(self, client, email, token=""):
        return client.post("/v1/account/signup", json={
            "name": email.split("@")[0], "password": self.password, "email": email, "invitation": token,
        })

    def admin(self, name):
        client = self.client()
        email = name + "@example.test"
        token, _, _ = issue_admin_invitation(email, workspace=name)
        response = self.signup(client, email, token)
        self.assertEqual(response.status_code, 201, response.text)
        return client

    def callback(self, client, mode, email):
        started = client.post("/v1/account/google/start", json={"mode": mode, "next": "/join"})
        self.assertEqual(started.status_code, 200, started.text)
        state = parse_qs(urlsplit(started.json()["url"]).query)["state"][0]
        client.cookies.set(google_login.FLOW_COOKIE, state, path="/v1/auth/callback/google")
        with patch.object(google_login, "verify", return_value=(email + "-subject", email, "OAuth test account")):
            return client.get("/v1/auth/callback/google", params={"state": state, "code": "test"}, follow_redirects=False)

    def test_operator_only_setup_renews_initial_invite_and_exposes_no_client_records(self):
        operator_email = "operator@example.test"
        staff_browser = self.client()
        self.assertEqual(self.callback(staff_browser, "sign-up", operator_email).headers["location"], "/join")
        user = staff_browser.get("/v1/account").json()
        with patch.dict(os.environ, {"PROOFLOOP_OPERATOR_ACCOUNT_ID": user["id"]}):
            self.assertTrue(staff_browser.get("/v1/account").json()["operator_available"])
            self.assertEqual(staff_browser.get("/v1/operations").status_code, 401)
            outsider = self.client()
            self.callback(outsider, "sign-up", "public@example.test")
            self.assertIn("operator_denied", self.callback(outsider, "operator", "public@example.test").headers["location"])
            self.assertEqual(outsider.get("/v1/operations").status_code, 401)
            operator = self.client()
            self.assertEqual(self.callback(operator, "operator", operator_email).headers["location"], "/operations")
            cookie = next(item for item in operator.cookies.jar if item.name == "proofloop_operations")
            self.assertEqual(cookie.path, "/api/v1/operations")
            operator.cookies.set(cookie.name, cookie.value, path="/v1/operations")
            self.assertEqual(operator.get("/v1/evaluation").status_code, 403)
            self.assertEqual(operator.get("/v1/training").status_code, 401)
            first = operator.post("/v1/operations/clients", json={"name": "Example Company", "email": "first@example.test"})
            self.assertEqual(first.status_code, 201, first.text)
            workspace = first.json()["id"]
            second = operator.post(f"/v1/operations/clients/{workspace}/invite", json={"email": "owner@example.test"})
            self.assertEqual(second.status_code, 201, second.text)
            self.assertEqual(self.signup(self.client(), "first@example.test", first.json()["token"]).status_code, 400)
            owner = self.client()
            accepted = self.signup(owner, "owner@example.test", second.json()["token"])
            self.assertEqual((accepted.json()["role"], accepted.json()["workspace_id"]), ("admin", workspace))
            renamed = owner.put("/v1/team/workspace", json={"name": "Example Learning Hub"})
            self.assertEqual((renamed.json()["workspace"], renamed.json()["workspace_id"]), ("Example Learning Hub", workspace))
            self.assertEqual(outsider.put("/v1/team/workspace", json={"name": "Unexpected rename"}).status_code, 403)
            self.assertEqual(owner.get("/v1/operations").status_code, 401)
            self.assertFalse(owner.get("/v1/account").json()["operator_available"])
            self.assertEqual(operator.post(f"/v1/operations/clients/{workspace}/invite",
                                           json={"email": "new@example.test"}).status_code, 409)
            started = int(time.time())
            with store.db() as connection:
                for key, stage, synthetic in (("trainee", "build", False), ("submitted", "complete", False),
                                               ("seed", "complete", True)):
                    connection.execute("INSERT INTO sessions (id, data) VALUES (?, ?)", (
                        key, json.dumps(dict(started=started, stage=stage, synthetic=synthetic)),
                    ))
            response = operator.get("/v1/operations")
            self.assertEqual(response.headers["cache-control"], "private, no-store")
            dashboard = response.json()
            self.assertTrue(dashboard["clients"][0]["has_admin"])
            self.assertEqual(dashboard["clients"][0]["administrators"], 1)
            self.assertEqual(dashboard["clients"][0]["evaluators"], 0)
            self.assertEqual(dashboard["clients"][0]["organization"], "Example Company")
            self.assertEqual(dashboard["clients"][0]["name"], "Example Learning Hub")
            self.assertEqual(len(dashboard["audit"]), 2)
            self.assertEqual(dashboard["users"]["admin"], {"accounts": 1, "google_linked": 0})
            self.assertEqual(dashboard["users"]["candidate"], {"accounts": 2, "google_linked": 2})
            self.assertEqual(len(dashboard["assessments"]), 14)
            self.assertEqual(sum(day["started"] for day in dashboard["assessments"]), 2)
            self.assertEqual(sum(day["completed"] for day in dashboard["assessments"]), 1)
            self.assertEqual(set(dashboard["services"]), {"redis", "laya", "rubric_jobs", "submissions"})
            self.assertNotIn("owner@example.test", json.dumps(dashboard))
            self.assertEqual(operator.post("/v1/operations/logout").status_code, 204)
            self.assertEqual(operator.get("/v1/operations").status_code, 401)

    def test_append_cohort_roster_preserves_history_and_blocks_conflicting_ids(self):
        owner, other = self.admin("north"), self.admin("south")
        sam = ("Sam", "sam@example.test", "Ops", "E-1")
        lee = ("Lee", "lee@example.test", "Ops", "E-2")

        def upload(rows, client=owner, name="Ops Team"):
            return client.post("/v1/training", data={"name": name}, files={"file": xlsx(rows)})

        first = upload([sam]).json()["id"]
        self.assertNotEqual(upload([sam], other).json()["id"], first)
        path = "/v1/training/" + first
        now = int(time.time())
        plan = dict(name="Baseline", challenge_id="retry-scheduler", opens=iso(now+600), closes=iso(now+4200))
        self.assertEqual(owner.post(path + "/rounds", json=plan).status_code, 201)
        merged = upload([sam, lee], name="  OPS  team ").json()
        self.assertEqual((merged["id"], merged["learners"], merged["added"], merged["skipped"], merged["rounds"]),
                         (first, 2, 1, 1, 1))
        self.assertEqual(upload([lee]).json()["added"], 0)
        self.assertEqual(upload([("New", "new@example.test", "Ops", "E-3"),
                                 ("Other", "other@example.test", "Ops", "e-1")]).status_code, 409)
        self.assertEqual(len(owner.get("/v1/training").json()), 1)
        report = owner.get(path).json()
        self.assertEqual(len(report["learners"]), 2)
        self.assertEqual(report["rounds"][0]["count"], 1)
        self.assertEqual(sorted(len(m["results"]) for m in report["learners"]), [0, 1])

    def test_training_schedule_validation_and_delivery(self):
        owner = self.admin("training")
        cohort = owner.post("/v1/training", data={"name": "Engineering"},
                            files={"file": xlsx([("Sam", "sam@example.test", "Ops", "E-1")])}).json()["id"]
        path = f"/v1/training/{cohort}"
        now = int(time.time())
        plan = dict(name="Baseline", challenge_id="retry-scheduler", opens=iso(now+3600), closes=iso(now+7200))
        for start, end in [(-60, 3600), (3600, 3500), (3600, 3601), (3600, 9*86400), (366*86400, 367*86400)]:
            bad = dict(plan, opens=iso(now+start), closes=iso(now+end))
            self.assertEqual(owner.post(path + "/rounds", json=bad).status_code, 422)
        naive = dict(plan, opens=plan["opens"].split("+")[0])
        self.assertEqual(owner.post(path + "/rounds", json=naive).status_code, 422)
        self.assertEqual(owner.get(path).json()["rounds"], [])
        with patch.dict(os.environ, {"BREVO_API_KEY": "test", "BREVO_FROM": "team@example.test"}):
            result = owner.post(path + "/rounds", json=plan).json()
            self.assertEqual((result["notices"], result["queued"]), (1, 1))
            self.assertEqual(owner.post(path + "/rounds", json=plan).status_code, 409)
            sent = []
            def respond(request):
                sent.append(json.loads(request.content))
                return httpx.Response(201, json={"messageId": "test"})
            original = httpx.Client
            with patch.object(notifications.httpx, "Client", side_effect=lambda **kw: original(transport=httpx.MockTransport(respond), **kw)):
                self.assertEqual(notifications.drain(), 1)
                self.assertEqual(notifications.drain(), 0)
            self.assertEqual(sent[0]["to"][0]["email"], "sam@example.test")
            self.assertNotIn("attachment", sent[0])
            self.assertNotIn("#code=", sent[0]["htmlContent"])
            self.assertIn("Baseline", sent[0]["subject"])
            mail = owner.get(path).json()["rounds"][0]["mail"]
            self.assertEqual(mail["training_scheduled"], {"sent": 1})
            self.assertEqual(mail["assessment_invite"], {"pending": 1})
            with store.db() as connection:
                due = connection.execute("SELECT available_at FROM email_outbox WHERE kind='assessment_invite'").fetchone()[0]
                self.assertEqual(due, now+2700)
            soon = owner.post(path + "/rounds", json=dict(plan, name="Practice", opens=iso(now+300))).json()
            self.assertEqual((soon["notices"], soon["queued"]), (0, 1))

    def test_training_rounds_reuse_roster_and_a_signed_in_learner(self):
        owner = self.admin("client-one")
        other = self.admin("client-two")
        learner, other_learner = self.client(), self.client()
        self.signup(learner, "employee@example.test")
        learner_account = learner.get("/v1/account").json()
        self.signup(other_learner, "other@example.test")
        private_challenge = {**TEMPLATES[0], "id": "private-training", "title": "Private training exercise"}
        with patch.object(runner, "evaluate", side_effect=evaluate_fixture):
            published = owner.put("/v1/admin/challenges/private-training", json=private_challenge)
        self.assertEqual(published.status_code, 200, published.text)
        self.assertNotIn("private-training", {row["id"] for row in other.get("/v1/admin/challenges").json()})
        self.assertNotIn("private-training", {row["id"] for row in learner.get("/v1/candidate").json()["challenges"]})
        self.assertEqual(learner.post("/v1/candidate/challenges/private-training").status_code, 404)
        created = owner.post("/v1/training", data={"name": "Engineering bootcamp"},
                             files={"file": xlsx([("Sam", "employee@example.test", "Engineering", "E-1")])})
        self.assertEqual(created.status_code, 201, created.text)
        cohort = created.json()["id"]
        self.assertEqual(other.get(f"/v1/training/{cohort}").status_code, 404)
        self.assertEqual(other.get(f"/v1/training/{cohort}/progress.xlsx").status_code, 404)
        self.assertEqual(learner.get(f"/v1/training/{cohort}").status_code, 403)
        progress = []
        for title, score in (("Baseline", 30), ("Follow-up", 50)):
            now = int(time.time())
            schedule = {"name": title, "challenge_id": "private-training", "opens": iso(now + 120), "closes": iso(now + 9500)}
            planned = owner.post(f"/v1/training/{cohort}/rounds", json=schedule)
            self.assertEqual(planned.status_code, 201, planned.text)
            day = planned.json()["id"]
            foreign_round = {**schedule, "challenge_id": "retry-scheduler"}
            self.assertEqual(other.post(f"/v1/training/{cohort}/rounds", json=foreign_round).status_code, 404)
            code = owner.get("/v1/drives/" + day).json()["roster"][0]["code"]
            with store.db() as connection:
                offset = 1 if title == "Baseline" else 0
                connection.execute(store.sql("UPDATE drives SET opens = ? WHERE id = ?"), (now - 5 - offset, day))
            self.assertEqual(owner.get("/v1/drives").json(), [])
            anonymous = self.client()
            info = anonymous.post("/v1/check-in", json={"code": code}).json()
            self.assertFalse(info["can_start"])
            self.assertIsNone(info["candidate"])
            self.assertEqual(anonymous.post("/v1/check-in/begin", json={"code": code}).status_code, 401)
            self.assertEqual(other_learner.post("/v1/check-in/begin", json={"code": code}).status_code, 403)
            begin = learner.post("/v1/check-in/begin", json={"code": code})
            self.assertEqual(begin.status_code, 200, begin.text)
            self.assertEqual(begin.json()["session"]["challenge"]["id"], "private-training")
            attempt = begin.json()["session"]["id"]
            self.assertEqual(learner.post("/v1/check-in/begin", json={"code": code}).json()["session"]["id"], attempt)
            self.assertEqual(other_learner.get("/v1/candidate/attempts/" + attempt).status_code, 404)
            self.assertEqual(other.get("/v1/evaluation/" + attempt).status_code, 404)
            self.assertEqual(learner.get("/v1/candidate/attempts/" + attempt).status_code, 200)
            self.assertTrue(notifications.training_reminder_due(code.replace("-", "")))
            practice = learner.post("/v1/candidate/challenges/retry-scheduler").json()["session"]["id"]
            self.assertNotEqual(practice, attempt)
            record = store.get("sessions", attempt)
            record["stage"] = "complete"
            record["build_results"] = [{"weight": 1, "passed": True}]
            if score == 50:
                record["debug_results"] = [{"weight": 1, "passed": True}]
            self.assertTrue(store.save_session(record))
            self.assertFalse(notifications.training_reminder_due(code.replace("-", "")))
            progress.append(attempt)
        assignments = learner.get("/v1/candidate").json()["training"]
        self.assertEqual(len(assignments), 2)
        self.assertEqual({round["organization"] for round in assignments}, {"client-one"})
        self.assertEqual(other_learner.get("/v1/candidate").json()["training"], [])
        claimed = learner.get("/v1/account").json()
        self.assertEqual((claimed["role"], claimed["workspace_id"]),
                         ("candidate", learner_account["workspace_id"]))
        self.assertNotEqual(claimed["workspace_id"], owner.get("/v1/account").json()["workspace_id"])
        report = owner.get(f"/v1/training/{cohort}").json()
        self.assertEqual(report["learners"][0]["employee_id"], "E-1")
        self.assertEqual({row["session_id"]: row["score"] for row in report["learners"][0]["results"]},
                         {progress[0]: 30, progress[1]: 50})
        self.assertEqual(sum(row["completed"] for row in report["rounds"]), 2)
        exported = owner.get(f"/v1/training/{cohort}/progress.xlsx")
        workbook = load_workbook(io.BytesIO(exported.content), read_only=True)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook.active.max_row, 3)

        direct = owner.post("/v1/assessments", json={"name": "Sam", "email": "employee@example.test",
                                                   "challenge_id": "private-training"})
        self.assertEqual(direct.status_code, 201, direct.text)
        now = int(time.time())
        placement = owner.post("/v1/drives", data={"name": "Hiring batch", "opens": iso(now + 120),
                               "closes": iso(now + 9500), "challenge_ids": ["private-training"]},
                               files={"file": xlsx([("Sam", "employee@example.test", "Engineering", "E-1")])})
        self.assertEqual(placement.status_code, 201, placement.text)
        placement_id = placement.json()["id"]
        with store.db() as connection:
            connection.execute(store.sql("UPDATE drives SET opens = ? WHERE id = ?"), (now - 5, placement_id))
        expected = {"cohort": set(progress)}
        for kind, campaign in (("individual", direct.json()["id"]), ("placement", placement_id)):
            code = owner.get("/v1/drives/" + campaign).json()["roster"][0]["code"]
            started = self.client().post("/v1/check-in/begin", json={"code": code})
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(started.json()["session"]["challenge"]["id"], "" if kind == "placement" else "private-training")
            expected[kind] = {started.json()["session"]["id"]}
        path = "/v1/evaluation"
        for kind, ids in expected.items():
            rows = owner.get(path, params={"source": kind}).json()
            self.assertEqual({row["id"] for row in rows}, ids)
            self.assertEqual({row["report"]["source"] for row in rows}, {kind})
        scope = {"source": "cohort", "group_id": cohort}
        self.assertEqual({row["id"] for row in owner.get(path, params=scope).json()}, set(progress))
        self.assertEqual(other.get(path, params=scope).json(), [])
        self.assertEqual(owner.get(path, params={**scope, "group_id": placement_id}).json(), [])
        sheets = load_workbook(io.BytesIO(owner.get(path + "/export.xlsx", params=scope).content), read_only=True)
        self.addCleanup(sheets.close)
        exports = list(sheets["Scorecards"].values)
        self.assertEqual(len(exports), 3)
        self.assertEqual({row[exports[0].index("Assessment type")] for row in exports[1:]}, {"Training cohort"})
        self.assertEqual({row[exports[0].index("Group")] for row in exports[1:]}, {"Engineering bootcamp"})
        self.assertEqual({row[exports[0].index("Round")] for row in exports[1:]}, {"Baseline", "Follow-up"})

    def test_unverified_address_cannot_claim_a_training_invitation(self):
        owner, learner = self.admin("client-verify"), self.client()
        created = owner.post("/v1/training", data={"name": "Verified cohort"},
                             files={"file": xlsx([("Sam", "employee@example.test", "Engineering", "E-1")])})
        cohort = created.json()["id"]
        now = int(time.time())
        planned = owner.post(f"/v1/training/{cohort}/rounds", json={
            "name": "Baseline", "challenge_id": "retry-scheduler", "opens": iso(now + 120), "closes": iso(now + 9500)})
        self.assertEqual(planned.status_code, 201, planned.text)
        day = planned.json()["id"]
        code = owner.get("/v1/drives/" + day).json()["roster"][0]["code"]
        with store.db() as connection:
            connection.execute(store.sql("UPDATE drives SET opens = ? WHERE id = ?"), (now - 5, day))
        with patch.dict(os.environ, {"RESEND_API_KEY": "tests-only", "RESEND_FROM": "ProofLoop <team@proofloop.example>"}):
            self.assertFalse(self.signup(learner, "employee@example.test").json()["email_verified"])
        info = learner.post("/v1/check-in", json={"code": code}).json()
        self.assertEqual((info["can_start"], info["verify_email"], info["candidate"]), (False, True, None))
        blocked = learner.post("/v1/check-in/begin", json={"code": code})
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("Confirm your email", blocked.text)
        with store.db() as connection:
            self.assertIsNone(connection.execute("SELECT account_id FROM training_members").fetchone()[0])
            token = json.loads(connection.execute("SELECT data FROM email_outbox WHERE kind = 'verify_email'").fetchone()[0])["token"]
        self.assertEqual(learner.post("/v1/account/verify", json={"token": token, "password": "A fresh password from the owner"}).status_code, 200)
        self.assertEqual(learner.post("/v1/check-in/begin", json={"code": code}).status_code, 200)

    def test_admin_generates_and_publishes_validated_workspace_challenge(self):
        owner = self.admin("authoring-owner")
        other = self.admin("another-workspace")
        candidate = self.client()
        self.assertEqual(self.signup(candidate, "authoring-candidate@example.test").status_code, 201)
        route = "/v1/admin/challenges"
        template = TEMPLATES[0]
        brief = {"title": "Retry scheduling workshop", "description": "Build a function that schedules retries.",
                 "language": template["language"], "minutes": 30, "budget": 9000}
        raw = {field: template[field] for field in ("description", "starter", "reference", "regression", "cases")}
        with (patch.dict(os.environ, {"GROQ_API_KEY": "test-authoring-key"}),
              patch.object(intelligence, "groq_json", return_value=(raw, {})) as model,
              patch.object(runner, "evaluate", side_effect=evaluate_fixture) as sandbox):
            self.assertEqual(candidate.post(route + "/generate", json=brief).status_code, 403)
            model.assert_not_called()
            generated = owner.post(route + "/generate", json=brief)
            self.assertEqual(generated.status_code, 200, generated.text)
            model.assert_called_once()
            self.assertEqual(sandbox.call_count, 2)
            payload = generated.json()
            challenge = payload["challenge"]
            slug = challenge["id"]
            self.assertFalse(challenge["published"])
            self.assertEqual((challenge["minutes"], challenge["budget"]), (30, 9000))
            self.assertEqual(payload["validation"]["build_passed"], len(challenge["cases"]))
            self.assertNotIn(slug, {row["id"] for row in owner.get(route).json()})
            self.assertEqual(owner.post(route + "/validate", json=challenge).status_code, 200)
            publish = {**challenge, "published": True}
            with patch.object(runner, "evaluate", side_effect=lambda code, adapter, cases, language: [
                {**case, "passed": True, "actual": case["expected"], "error": None} for case in cases
            ]):
                rejected = owner.put(f"{route}/{slug}", json=publish)
                self.assertEqual(rejected.status_code, 422, rejected.text)
                self.assertIn("injected bug", rejected.json()["detail"])
            saved = owner.put(f"{route}/{slug}", json=publish)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertTrue(saved.json()["published"])
            self.assertNotIn(slug, {row["id"] for row in other.get(route).json()})
            self.assertNotIn(slug, {row["id"] for row in candidate.get("/v1/candidate").json()["challenges"]})

    def test_operator_publishes_practice_and_manages_circuit(self):
        from api.race_updates import RaceUpdates
        relay = patch.object(app.state, "race_updates", RaceUpdates(), create=True)
        relay.start()
        self.addCleanup(relay.stop)
        operator = self.client()
        email = "platform-operator@example.test"
        self.callback(operator, "sign-up", email)
        account_id = operator.get("/v1/account").json()["id"]
        owner, candidate = self.admin("client-library"), self.client()
        self.signup(candidate, "practice-only@example.test")
        with patch.dict(os.environ, {"PROOFLOOP_OPERATOR_ACCOUNT_ID": account_id}):
            self.assertTrue(operator.get("/v1/account").json()["operator_available"])
            self.assertFalse(owner.get("/v1/account").json()["operator_available"])
            self.assertEqual(owner.get("/v1/operations/challenges").status_code, 401)
            self.assertEqual(owner.put("/v1/operations/circuit", json={"enabled": False}).status_code, 401)
            self.assertEqual(self.callback(operator, "operator", email).headers["location"], "/operations")
            cookie = next(item for item in operator.cookies.jar if item.name == "proofloop_operations")
            operator.cookies.set(cookie.name, cookie.value, path="/v1/operations")

            slug = "operator-practice"
            record = {**TEMPLATES[0], "id": slug, "title": "Global practice exercise", "published": False}
            route = "/v1/operations/challenges/" + slug
            self.assertEqual(operator.put(route, json=record).status_code, 200)
            self.assertEqual(candidate.post("/v1/candidate/challenges/" + slug).status_code, 404)
            with patch.object(runner, "evaluate", side_effect=evaluate_fixture):
                published = operator.put(route, json={**record, "published": True})
            self.assertEqual(published.status_code, 200, published.text)
            library = candidate.get("/v1/candidate").json()["challenges"]
            practice = next(row for row in library if row["id"] == slug)
            self.assertNotIn("reference", practice)
            self.assertTrue(all(not row.get("hidden") for row in practice["cases"]))
            self.assertEqual(candidate.post("/v1/candidate/challenges/" + slug).status_code, 200)
            self.assertNotIn(slug, {row["id"] for row in owner.get("/v1/admin/challenges").json()})
            self.assertEqual(owner.post("/v1/assessments", json={"name": "Private candidate",
                             "email": "invite@example.test", "challenge_id": slug}).status_code, 422)

            circuit = "/v1/operations/circuit"
            data = operator.get(circuit).json()
            template = data["questions"][0]
            question = {**template, "task": "A unique prompt exercise from operations.", "published": False}
            endpoint = circuit + "/questions/qa-operator-question"
            telling = {**question, "choices": [{**question["choices"][0], "text": "x" * 200}, *question["choices"][1:]]}
            rejected = operator.put(endpoint, json=telling)
            self.assertEqual(rejected.status_code, 422)
            self.assertIn("more than 30% longer", rejected.text)
            self.assertEqual(operator.put(endpoint, json=question).status_code, 200)
            self.assertNotIn("qa-operator-question", {row["id"] for row in published_questions(template["difficulty"])})
            self.assertEqual(operator.put(endpoint, json={**question, "published": True}).status_code, 200)
            self.assertIn("qa-operator-question", {row["id"] for row in published_questions(template["difficulty"])})
            for built_in in data["questions"]:
                if (built_in["difficulty"], built_in["skill"]) == (template["difficulty"], template["skill"]):
                    result = operator.put(circuit + "/questions/" + built_in["id"], json={**built_in, "published": False})
                    self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(operator.put(endpoint, json=question).status_code, 422)
            host = {"name": "Practice Candidate", "car": "rally", "difficulty": template["difficulty"]}
            created = candidate.post("/v1/races", json=host)
            self.assertEqual(created.status_code, 201)
            self.assertEqual(operator.put(circuit, json={"enabled": False}).status_code, 200)
            self.assertEqual(candidate.post("/v1/races", json=host).status_code, 409)
            self.assertEqual(candidate.get("/v1/races/tutorial").status_code, 200)
            code = created.json()["room"]["code"]
            path = "/v1/races/" + code
            self.assertEqual(candidate.post(path + "/join", json={"name": "Second Driver", "car": "wedge"}).status_code, 200)
            started = candidate.post(path + "/start", headers={"X-Race-Token": created.json()["token"]})
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(operator.put(endpoint, json={**question, "task": "Updated for the next race.",
                                                          "published": True}).status_code, 200)
            with store.db() as connection:
                active = json.loads(connection.execute(store.sql("SELECT data FROM race_rooms WHERE code = ?"), (code,)).fetchone()[0])
            self.assertIn(question["task"], {row["task"] for row in active["questions"]})
            self.assertEqual(operator.put(circuit, json={"enabled": True}).status_code, 200)
            self.assertEqual(candidate.post("/v1/races", json=host).status_code, 201)

    def test_team_admin_can_renew_cancel_and_revoke_only_own_evaluators(self):
        owner, outsider = self.admin("team-one"), self.admin("team-two")
        email = "reviewer@example.test"
        original = owner.post("/v1/team/invitations", json={"email": email}).json()["token"]
        self.assertEqual(owner.get("/v1/team/invitations").json(), [email])
        renewed = owner.post("/v1/team/invitations", json={"email": email}).json()["token"]
        self.assertEqual(self.signup(self.client(), email, original).status_code, 400)
        self.assertEqual(owner.post("/v1/team/invitations/cancel", json={"email": email}).status_code, 204)
        self.assertEqual(self.signup(self.client(), email, renewed).status_code, 400)
        token = owner.post("/v1/team/invitations", json={"email": email}).json()["token"]
        evaluator = self.client()
        member = self.signup(evaluator, email, token).json()
        path = "/v1/team/members/" + member["id"]
        self.assertEqual(evaluator.delete(path).status_code, 403)
        self.assertEqual(outsider.delete(path).status_code, 404)
        self.assertEqual(owner.delete(path).status_code, 204)
        self.assertEqual(evaluator.get("/v1/account").status_code, 401)
        relogged = evaluator.post("/v1/account/login", json={"email": email, "password": self.password}).json()
        self.assertEqual((relogged["role"], relogged["workspace"]), ("candidate", "Personal practice"))

    def test_brevo_adapter_delivers_qr_attachment_with_private_link(self):
        with patch.dict(os.environ, {"BREVO_API_KEY": "key-for-tests", "BREVO_FROM": "ProofLoop <sender@example.test>"}):
            self.assertEqual(notifications.mail_mode(), "live")
            now = int(time.time())
            with store.db() as connection:
                self.assertTrue(notifications.schedule_invitation(connection, "TEST-PRIVATE-CODE", {
                    "email": "participant@example.test", "name": "Sam",
                }, "Baseline", now, now + 400, cohort="Training and QA"))
            received = []
            original = httpx.Client
            transport = httpx.MockTransport(lambda req: received.append(req) or httpx.Response(201, json={"messageId": "test"}))
            with patch.object(notifications.httpx, "Client", side_effect=lambda **kw: original(transport=transport, **kw)):
                self.assertEqual(notifications.drain(), 1)
                self.assertEqual(notifications.drain(), 0)
            payload = json.loads(received[0].content)
            self.assertEqual(received[0].url.host, "api.brevo.com")
            self.assertEqual(payload["to"], [{"email": "participant@example.test"}])
            self.assertEqual(payload["attachment"][0]["name"], "proofloop-check-in.png")
            self.assertNotIn("cid:", payload["htmlContent"])
            self.assertIn("/join#code=TEST-PRIVATE-CODE", payload["textContent"])
            self.assertEqual(len(payload["headers"]["IdempotencyKey"]), 64)
