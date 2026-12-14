import io
import os
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from proctor_fixture import checks
from api import accounts, store
from api.catalog import TEMPLATES
from api.main import app, initial
from api.provision_admin import issue_admin_invitation


def xlsx(rows):
    book = Workbook()
    book.active.append(["Name", "Email", "Branch", "Student ID"])
    for row in rows:
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return ("roster.xlsx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def iso(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat()


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        settings = patch.multiple(store, SQLITE_PATH=Path(self.temp.name) / "placement.sqlite", DATABASE_URL="")
        settings.start()
        self.addCleanup(settings.stop)
        environment = patch.dict(os.environ, {"PROOFLOOP_PROXY_TOKEN": "", "ADMIN_ACCESS_KEY": "legacy-test-key"})
        environment.start()
        self.addCleanup(environment.stop)
        self.owner = self.client()
        self.password = "integration-password-12"
        response = self.register_admin(self.owner, "owner@example.test")
        self.assertEqual(response.status_code, 201, response.text)
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        self.workspace_id = response.json()["workspace_id"]

    def client(self):
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def signup(self, client, email, **fields):
        return client.post("/v1/account/signup", json={"email": email, "name": "ProofLoop Test", "password": self.password,
                                                       "workspace": "Hiring Lab", **fields})

    def register_admin(self, client, email):
        token, _, _ = issue_admin_invitation(email, workspace="Hiring Lab")
        return self.signup(client, email, invitation=token)

    def make_drive(self):
        now = int(time.time())
        rows = [(f"Candidate {i}", f"candidate{i}@example.test", "Engineering", f"S-{i}") for i in range(6)]
        pool = [("challenge_ids", "invoice-total"), ("challenge_ids", "usage-rollup")]
        fields = {key: [value for field, value in pool if field == key] for key, _ in pool}
        result = self.owner.post("/v1/drives", data={"name": "Engineering intake", "opens": iso(now + 180),
                                 "closes": iso(now + 7200), **fields}, files={"file": xlsx(rows)})
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["id"]

    def test_drive_rehearsal_uses_only_frozen_tasks_and_never_creates_attempts(self):
        path = "/v1/drives/" + self.make_drive()
        check = path + "/readiness"
        other = self.client()
        self.register_admin(other, "other@example.test")
        self.assertEqual(other.post(check).status_code, 404)
        with patch("api.main.verify_challenge", return_value={"build_passed": 6, "debug_case_count": 6}) as verify:
            result = self.owner.post(check)
            self.assertEqual(result.status_code, 200)
            self.assertEqual((verify.call_count, result.json()["cases"]), (2, 24))
            self.assertNotIn("reference", result.text)
            self.assertEqual(self.owner.get(path).json()["started"], 0)
            with store.db() as connection:
                connection.execute(store.sql("UPDATE drives SET opens = ? WHERE id = ?"),
                                   (int(time.time()) - 60, path.split("/")[-1]))
            self.assertEqual(self.owner.post(check).status_code, 409)
            self.assertEqual(verify.call_count, 2)

    @patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"})
    def test_scheduled_check_in_atomic_resume_and_export(self):
        drive_id = self.make_drive()
        detail = self.owner.get("/v1/drives/" + drive_id).json()
        self.assertEqual(detail["status"], "scheduled")
        roster = detail["roster"]
        self.assertEqual(len({row["code"] for row in roster}), 6)
        self.assertEqual(sum(row["challenge_id"] == "invoice-total" for row in roster), 3)
        code = roster[0]["code"]
        invite = {"code": code}
        candidate = self.client()
        self.assertIsNone(candidate.post("/v1/check-in", json=invite).json()["candidate"])
        with patch("api.drives.time") as clock:
            clock.time.return_value = detail["opens"] - 901
            self.assertEqual(candidate.post("/v1/check-in/begin", json=invite).status_code, 403)
        qr = self.owner.post(f"/v1/drives/{drive_id}/invitations/qr", json={"origin": "https://proofloop.example", **invite})
        self.assertEqual(qr.status_code, 200, qr.text[:100] if not qr.is_success else "")
        self.assertTrue(qr.content.startswith(b"\x89PNG"))
        exported = self.owner.get(f"/v1/drives/{drive_id}/invitations.xlsx", params={"origin": "https://proofloop.example"})
        self.assertEqual(exported.status_code, 200)
        book = load_workbook(io.BytesIO(exported.content))
        self.assertEqual(book.active.max_row, 7)
        self.assertEqual(book.active["G2"].value, "https://proofloop.example/join#code=" + code)

        now = int(time.time())
        with store.db() as connection:
            connection.execute(store.sql("UPDATE drives SET opens = ?, closes = ? WHERE id = ?"), (now - 60, now + 300, drive_id))
        self.assertEqual(candidate.post("/v1/check-in", json=invite).json()["candidate"], roster[0]["name"])
        with ThreadPoolExecutor(max_workers=4) as executor:
            responses = list(executor.map(lambda _: candidate.post("/v1/check-in/begin", json=invite), range(4)))
        self.assertTrue(all(item.status_code == 200 for item in responses), [item.status_code for item in responses])
        records = [item.json() for item in responses]
        self.assertEqual(len({item["session"]["id"] for item in records}), 1)
        self.assertEqual(len({item["access"] for item in records}), 1)
        self.assertEqual(self.client().post("/v1/check-in/begin", json=invite).status_code, 403)
        session = records[0]["session"]
        self.assertEqual(session["deadline"], now + 300)
        self.assertEqual(session["challenge"]["id"], "")
        self.assertNotIn("reference", session["challenge"])
        self.assertTrue(all(case["id"] not in {"case-5", "case-6", "case-7", "case-8"} for case in session["challenge"]["cases"]))
        self.assertEqual(candidate.get("/v1/sessions/" + session["id"], headers={"X-Session-Key": records[0]["access"]}).status_code, 200)

        other = self.client()
        self.assertEqual(self.register_admin(other, "other@example.test").status_code, 201)
        self.assertEqual(other.get("/v1/drives/" + drive_id).status_code, 404)
        self.assertEqual(other.get("/v1/evaluation/" + session["id"]).status_code, 404)
        self.assertEqual(other.get("/v1/evaluation").json(), [])
        self.assertEqual(self.owner.get("/v1/evaluation", params={"drive_id": drive_id}).json()[0]["id"], session["id"])
        self.assertEqual(candidate.get("/v1/evaluation", headers={"X-Workspace-Key": "legacy-test-key"}).json(), [])
        with store.db() as connection:
            connection.execute(store.sql("UPDATE drives SET closes = ? WHERE id = ?"), (now - 1, drive_id))
        self.assertEqual(candidate.post("/v1/check-in/begin", json=invite).status_code, 410)

    @patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"})
    def test_early_setup_keeps_task_private_and_late_start_gets_full_duration(self):
        drive = self.owner.get("/v1/drives/" + self.make_drive()).json()
        candidate, stranger = self.client(), self.client()
        assignment = drive["roster"][0]
        invite = {"code": assignment["code"]}
        begin = "/v1/check-in/begin"
        info = candidate.post("/v1/check-in", json=invite).json()
        self.assertTrue(info["early_setup"])
        self.assertEqual(info["setup_opens"], drive["opens"] - 900)
        result = candidate.post(begin, json=invite).json()
        session = result["session"]
        self.assertEqual(session["stage"], "setup")
        self.assertEqual(session["deadline"], drive["closes"])
        self.assertNotIn(assignment["challenge_id"], str(result))
        self.assertEqual((session["code"], session["revisions"], session["challenge"]["cases"]), ("", [], []))
        path = "/v1/sessions/" + session["id"]
        headers = {"X-Session-Key": result["access"]}
        payload = dict(client=str(uuid.uuid4()), consent=True, camera=True, fullscreen=True,
                       visible=True, lighting_ok=True, **checks())
        ready = path + "/proctor/ready"
        self.assertEqual(candidate.post(ready, headers=headers, json=payload).status_code, 403)
        self.assertEqual(candidate.post(path + "/run", headers=headers).status_code, 423)
        self.assertEqual(candidate.post(path + "/submit", headers=headers).status_code, 422)
        self.assertNotIn(assignment["challenge_id"], candidate.get(path, headers=headers).text)
        # A candidate who only prepared before the cutoff cannot start afterwards.
        waiting = candidate.post(begin, json={"code": drive["roster"][1]["code"]}).json()
        with patch("api.main.time") as clock:
            clock.time.return_value = drive["closes"]
            late = candidate.post("/v1/sessions/" + waiting["session"]["id"] + "/proctor/ready",
                                  headers={"X-Session-Key": waiting["access"]}, json=payload).json()
        self.assertEqual(late["session"]["completion_reason"], "not_started")
        self.assertNotIn("pass", late)
        self.assertEqual(late["session"]["challenge"]["id"], "")
        start = drive["closes"] - 1
        with patch("api.main.time") as clock:
            clock.time.return_value = start
            opened = candidate.post(ready, headers=headers, json=payload).json()["session"]
        self.assertEqual(opened["challenge"]["id"], assignment["challenge_id"])
        self.assertEqual(opened["started"], start)
        self.assertEqual(opened["deadline"], start + opened["challenge"]["minutes"] * 60)
        with patch("api.drives.time") as clock:
            clock.time.return_value = drive["closes"]
            self.assertTrue(candidate.post("/v1/check-in", json=invite).json()["can_resume"])
            self.assertFalse(stranger.post("/v1/check-in", json=invite).json()["can_resume"])
            self.assertEqual(stranger.post(begin, json=invite).status_code, 410)
            self.assertEqual(candidate.post(begin, json={"code": drive["roster"][2]["code"]}).status_code, 410)
            resumed = candidate.post(begin, json=invite).json()["session"]
            self.assertEqual((resumed["id"], resumed["deadline"]), (session["id"], opened["deadline"]))
            clock.time.return_value = opened["deadline"]
            self.assertEqual(candidate.post(begin, json=invite).status_code, 410)

    @patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "0"})
    def test_short_start_window_without_proctoring_does_not_allow_early_access(self):
        opens = int(time.time()) + 300
        result = self.owner.post("/v1/drives", data={"name": "Intake", "opens": iso(opens),
                                 "closes": iso(opens + 60), "challenge_ids": ["retry-scheduler"]},
                                 files={"file": xlsx([("Guest", "guest@example.test", "", "")])})
        self.assertEqual(result.status_code, 201, result.text)
        drive = self.owner.get("/v1/drives/" + result.json()["id"]).json()
        invite = {"code": drive["roster"][0]["code"]}
        guest = self.client()
        self.assertFalse(guest.post("/v1/check-in", json=invite).json()["early_setup"])
        self.assertEqual(guest.post("/v1/check-in/begin", json=invite).status_code, 403)
        with store.db() as db:
            db.execute(store.sql("UPDATE drives SET opens = ?, closes = ? WHERE id = ?"),
                       (opens - 310, opens - 250, drive["id"]))
        started = guest.post("/v1/check-in/begin", json=invite).json()["session"]
        self.assertEqual(started["deadline"] - started["started"], 1200)

    @patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"})
    def test_setup_transfer_revokes_old_browser_and_keeps_the_same_attempt(self):
        drive = "/v1/drives/" + self.make_drive()
        with store.db() as connection:
            connection.execute(store.sql("UPDATE drives SET opens = ? WHERE id = ?"),
                               (int(time.time()) - 60, drive.split("/")[-1]))
        link = {"code": self.owner.get(drive).json()["roster"][0]["code"]}
        old, new, other = self.client(), self.client(), self.client()
        self.register_admin(other, "other@example.test")
        begin = "/v1/check-in/begin"
        first = old.post(begin, json=link).json()
        detail = self.owner.get(drive).json()
        self.assertEqual((detail["started"], detail["roster"][0]["status"]), (0, "setup"))
        payload = dict(link, reason="Laptop replacement")
        self.assertEqual(other.post(drive + "/reissue", json=payload).status_code, 404)
        replacement = self.owner.post(drive + "/reissue", json=payload).json()
        self.assertEqual(old.post(begin, json=link).status_code, 404)
        key = first["session"]["id"]
        self.assertEqual(old.get("/v1/sessions/" + key, headers={"X-Session-Key": first["access"]}).status_code, 404)
        second = new.post(begin, json=replacement).json()
        self.assertEqual(second["session"]["id"], key)
        self.assertNotEqual(second["access"], first["access"])
        self.assertEqual(old.post(begin, json=replacement).status_code, 403)
        record = store.get("sessions", key)
        record["stage"] = "build"
        self.assertTrue(store.save_session(record))
        self.assertEqual(self.owner.post(drive + "/reissue", json=dict(replacement, reason="Retry setup")).status_code, 409)

    def test_team_signup_login_and_excel_validation(self):
        invited = self.owner.post("/v1/team/invitations", json={"email": "review@example.test"})
        self.assertEqual(invited.status_code, 201)
        token = invited.json()["token"]
        reviewer = self.client()
        self.assertEqual(self.signup(reviewer, "wrong@example.test", invitation=token).status_code, 400)
        registered = self.signup(reviewer, "review@example.test", invitation=token)
        self.assertEqual(registered.status_code, 201, registered.text)
        self.assertEqual(registered.json()["role"], "evaluator")
        self.assertEqual(registered.json()["workspace_id"], self.workspace_id)
        self.assertEqual(self.signup(self.client(), "review@example.test", invitation=token).status_code, 400)
        self.assertEqual(reviewer.get("/v1/evaluation").status_code, 200)
        self.assertEqual(reviewer.get("/v1/drives").json(), [])
        self.assertEqual(reviewer.get("/v1/admin/challenges").status_code, 403)
        self.assertEqual(reviewer.post("/v1/account/logout").status_code, 204)
        self.assertEqual(reviewer.get("/v1/account").status_code, 401)
        self.assertEqual(reviewer.post("/v1/account/login", json={"email": "review@example.test", "password": "bad"}).status_code, 401)
        self.assertEqual(reviewer.post("/v1/account/login", json={"email": "review@example.test", "password": self.password}).status_code, 200)

        duplicates = [("First", "student@example.test", "", 1), ("Second", "STUDENT@example.test", "", 2)]
        malformed = [("=1+1", "formula@example.test", "", 3)]
        for sample in (duplicates, malformed):
            error = self.owner.post("/v1/drives/preview", files={"file": xlsx(sample)})
            self.assertEqual(error.status_code, 422)
        valid = self.owner.post("/v1/drives/preview", files={"file": xlsx([("First", "student@example.test", "Engineering", 1)])})
        self.assertEqual(valid.json(), {"count": 1, "sample": [{"name": "First", "email": "student@example.test", "department": "Engineering", "external_id": "1"}]})

    def test_evaluator_schedule_scorecard_and_single_export_are_workspace_scoped(self):
        key = self.owner.post("/v1/team/invitations", json={"email": "read@example.test"}).json()["token"]
        reviewer, other, learner = self.client(), self.client(), self.client()
        self.assertEqual(self.signup(reviewer, "read@example.test", invitation=key).status_code, 201)
        self.register_admin(other, "elsewhere@example.test")
        self.signup(learner, "learner@example.test")
        drive = self.make_drive()
        roster = self.owner.get("/v1/drives/" + drive).json()["roster"]
        schedule = reviewer.get("/v1/drives")
        self.assertEqual(schedule.json()[0]["status_counts"], {"invited": 6})
        self.assertNotIn(roster[0]["code"], schedule.text)
        self.assertNotIn(roster[0]["email"], schedule.text)
        self.assertEqual(reviewer.get("/v1/drives/" + drive).status_code, 403)
        self.assertEqual(reviewer.get("/v1/drives/" + drive + "/invitations.xlsx",
                                      params={"origin": "https://proofloop.example"}).status_code, 403)
        attempts = []
        for i in range(2):
            body = dict(name="Same Name", email=f"recipient{i}@example.test", challenge_id="retry-scheduler")
            self.assertEqual(reviewer.post("/v1/assessments", json=body).status_code, 403)
            campaign = self.owner.post("/v1/assessments", json=body).json()["id"]
            code = self.owner.get("/v1/drives/" + campaign).json()["roster"][0]["code"]
            invitations = reviewer.get("/v1/assessments")
            self.assertIn(body["email"], invitations.text)
            self.assertNotIn(code, invitations.text)
            session = self.client().post("/v1/check-in/begin", json={"code": code}).json()["session"]
            self.assertNotIn("candidate_email", session)
            attempts.append(session["id"])
        for route in ("/v1/drives", "/v1/assessments", "/v1/evaluation"):
            self.assertEqual(learner.get(route).status_code, 403)
            self.assertEqual(other.get(route).json(), [])
        rows = reviewer.get("/v1/evaluation").json()
        self.assertEqual({row["id"] for row in rows}, set(attempts))
        for row in rows:
            detail = reviewer.get("/v1/evaluation/" + row["id"]).json()
            self.assertEqual(detail["candidate_email"], f"recipient{attempts.index(row['id'])}@example.test")
            for field in ("report", "model", "candidate_email", "run_count", "revision_count", "build_counts", "debug_counts"):
                self.assertEqual(detail[field], row[field])
            self.assertNotIn("candidate_email", store.get("sessions", row["id"]))
        path = "/v1/evaluation/export.xlsx"
        params = {"attempt_id": attempts[0]}
        exported = reviewer.get(path, params=params)
        sheet = load_workbook(io.BytesIO(exported.content))["Scorecards"]
        self.assertEqual(sheet.max_row, 2)
        self.assertEqual(sheet.cell(2, 28).value, attempts[0])
        self.assertEqual(other.get(path, params=params).status_code, 404)
        self.assertEqual(learner.get(path, params=params).status_code, 403)
        self.assertEqual(reviewer.get(path, params={"attempt_id": ""}).status_code, 404)
        self.assertEqual(reviewer.get(path, params={**params, "drive_id": drive}).status_code, 404)

    def test_direct_assessment_is_available_without_a_drive(self):
        invite = self.owner.post("/v1/assessments", json={"name": "Direct Candidate", "email": "direct@example.test", "challenge_id": "retry-scheduler"})
        self.assertEqual(invite.status_code, 201, invite.text)
        self.assertEqual(self.owner.get("/v1/drives").json(), [])
        listed = self.owner.get("/v1/assessments").json()[0]
        self.assertEqual(listed["candidate"], "Direct Candidate")
        roster = self.owner.get("/v1/drives/" + listed["id"]).json()["roster"]
        result = self.client().post("/v1/check-in/begin", json={"code": roster[0]["code"]})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["session"]["candidate"], "Direct Candidate")
        self.assertEqual(self.owner.get("/v1/evaluation").json()[0]["id"], result.json()["session"]["id"])

    def test_profile_avatar_survives_sign_in_and_stays_account_scoped(self):
        endpoint = "/v1/account/avatar"
        self.assertIsNone(self.owner.get("/v1/account").json()["avatar"])

        self.assertEqual(self.client().put(endpoint, json={"avatar": "beanie"}).status_code, 401)
        self.assertEqual(self.owner.put(endpoint, json={"avatar": "https://other.example/avatar"}).status_code, 422)
        chosen = self.owner.put(endpoint, json={"avatar": "beanie"})
        self.assertEqual(chosen.status_code, 200, chosen.text)
        self.assertEqual(chosen.json()["avatar"], "beanie")

        invitation = self.owner.post("/v1/team/invitations", json={"email": "avatar-reviewer@example.test"}).json()
        reviewer = self.client()
        registered = self.signup(reviewer, "avatar-reviewer@example.test", invitation=invitation["token"])
        self.assertIsNone(registered.json()["avatar"])
        self.assertEqual(reviewer.put(endpoint, json={"avatar": "star-glasses"}).json()["avatar"], "star-glasses")
        self.assertEqual(self.owner.get("/v1/account").json()["avatar"], "beanie")

        self.assertEqual(self.owner.post("/v1/account/logout").status_code, 204)
        restored = self.owner.post("/v1/account/login", json={"email": "owner@example.test", "password": self.password})
        self.assertEqual(restored.json()["avatar"], "beanie")
        self.assertIsNone(self.owner.put(endpoint, json={"avatar": None}).json()["avatar"])
        self.assertIsNone(self.owner.get("/v1/account").json()["avatar"])

    def test_public_signup_cannot_grant_staff_and_existing_candidate_can_accept(self):
        email = "candidate@example.test"
        candidate = self.client()
        account = self.signup(candidate, email, role="admin").json()
        self.assertEqual(account["role"], "candidate")
        with store.db() as connection:
            connection.execute(store.sql("UPDATE users SET role = 'admin' WHERE id = ?"), (account["id"],))
        self.assertEqual(candidate.get("/v1/account").json()["role"], "candidate")
        self.assertEqual(candidate.get("/v1/admin/challenges").status_code, 403)
        self.assertEqual(candidate.post("/v1/team/invitations", json={"email": "staff@example.test"}).status_code, 403)
        personal = candidate.post("/v1/candidate/challenges/retry-scheduler").json()["session"]["id"]

        invited = self.owner.post("/v1/team/invitations", json={"email": email})
        self.assertEqual(invited.status_code, 201)
        invitation = invited.json()["token"]
        payload = {"email": email, "password": self.password, "invitation": invitation}
        accepted = self.client()
        outcome = accepted.post("/v1/account/login", json=payload)
        self.assertEqual(outcome.status_code, 200, outcome.text)
        self.assertEqual((outcome.json()["id"], outcome.json()["role"], outcome.json()["workspace_id"]),
                         (account["id"], "evaluator", self.workspace_id))
        self.assertEqual(candidate.get("/v1/account").status_code, 401)
        self.assertEqual(accepted.get("/v1/candidate/attempts/" + personal).status_code, 200)
        self.assertEqual(accepted.get("/v1/evaluation").json(), [])
        self.assertEqual(accepted.post("/v1/team/invitations", json={"email": "staff@example.test"}).status_code, 403)
        self.assertEqual(self.client().post("/v1/account/login", json=payload).status_code, 400)

    def test_untrusted_inviter_cannot_leave_a_claimable_evaluator_link(self):
        invite = self.owner.post("/v1/team/invitations", json={"email": "review@example.test"}).json()["token"]
        owner_id = self.owner.get("/v1/account").json()["id"]
        with store.db() as connection:
            connection.execute(store.sql("DELETE FROM staff_grants WHERE user_id = ?"), (owner_id,))
        self.assertEqual(self.signup(self.client(), "review@example.test", invitation=invite).status_code, 400)

    def test_retired_roles_denied_and_candidate_sessions_isolated(self):
        browser = self.client()
        another_browser = self.client()
        for role in ("candidate", "admin", "evaluator"):
            email = role + "@demo.proofloop.test"
            self.assertEqual(browser.post("/v1/account/login", json={"email": email, "password": self.password}).status_code, 401)
            self.assertEqual(self.signup(browser, email).status_code, 409)
        candidate = self.signup(browser, "practice@example.test").json()
        self.assertEqual(candidate["role"], "candidate")
        self.assertEqual(browser.get("/v1/evaluation").status_code, 403)
        self.assertEqual(browser.get("/v1/admin/challenges").status_code, 403)
        self.assertTrue(browser.get("/v1/candidate").json()["challenges"])
        start = "/v1/candidate/challenges/retry-scheduler"
        with ThreadPoolExecutor(max_workers=3) as pool:
            attempts = list(pool.map(lambda _: browser.post(start).json(), range(3)))
        self.assertTrue(all(item["session"]["practice"] and "proctor" not in item["session"] for item in attempts))
        self.assertTrue(browser.get("/v1/candidate").json()["attempts"][0]["practice"])
        ids = {item["session"]["id"] for item in attempts}
        self.assertEqual(len(ids), 1)
        sid, = ids
        headers = {"X-Session-Key": attempts[0]["access"]}
        attempt_link = "/v1/candidate/attempts/" + sid
        self.assertEqual(browser.get(attempt_link).json()["session"]["id"], sid)
        self.assertEqual(self.client().get(attempt_link).status_code, 401)
        self.signup(another_browser, "other@example.test")
        self.assertEqual(another_browser.get(attempt_link).status_code, 404)
        self.assertEqual(browser.get("/v1/sessions/"+sid, headers=headers).status_code, 200)
        self.assertEqual(self.client().get("/v1/sessions/"+sid, headers=headers).status_code, 404)

        self.assertEqual(self.owner.get("/v1/evaluation/"+sid).status_code, 404)
        self.assertEqual(browser.post("/v1/account/logout").status_code, 204)
        self.assertEqual(browser.get(attempt_link).status_code, 401)
        self.assertEqual(browser.post("/v1/account/login", json={"email": candidate["email"], "password": self.password}).json()["id"], candidate["id"])
        self.assertEqual(browser.get(attempt_link).json()["session"]["id"], sid)

    def test_retired_workspace_sessions_and_passwords(self):
        browser = self.client()
        user = self.signup(browser, "retired@example.test").json()
        with store.db() as db:
            db.execute("INSERT INTO demo_workspaces (id, token) VALUES (?, ?)", (user["workspace_id"], "test-workspace"))
        self.assertEqual(browser.get("/v1/account").status_code, 401)
        store.initialize()
        with store.db() as db:
            self.assertEqual(db.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()[0], "")
            self.assertFalse(db.execute("SELECT 1 FROM account_sessions WHERE user_id = ?", (user["id"],)).fetchone())
        self.assertEqual(browser.post("/v1/account/login", json={"email": user["email"], "password": self.password}).status_code, 401)
