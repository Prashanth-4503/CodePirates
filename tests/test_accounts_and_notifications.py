from proctor_fixture import checks, photo
import base64
import json
import os
import secrets
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from api import accounts, google_login, notifications, store
from api.main import app, initial
from api.catalog import TEMPLATES
from api.provision_admin import issue_admin_invitation
from test_placement import iso, xlsx


class IdentityAndMailTests(unittest.TestCase):
    password = "passwords-are-long"
    owner_email = "owner@example.test"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        database = patch.multiple(store, SQLITE_PATH=Path(temp.name) / "accounts.sqlite", DATABASE_URL="")
        database.start()
        self.addCleanup(database.stop)
        env = patch.dict(os.environ, {
            "GOOGLE_CLIENT_ID": "client.tests.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET": "synthetic-only",
            "PROOFLOOP_APP_ORIGIN": "https://proofloop.example",
            "PROOFLOOP_PROXY_TOKEN": "",
            "RESEND_API_KEY": "synthetic-only",
            "RESEND_FROM": "ProofLoop <hello@proofloop.example>",
            "PROOFLOOP_CRON_SECRET": "synthetic-cron",
        })
        env.start()
        self.addCleanup(env.stop)
        store.initialize()

    def test_shared_network_and_individual_account_limits(self):
        client = self.client()
        path = "/v1/account/google/start"
        for _ in range(100):
            client.cookies.clear()
            self.assertEqual(client.post(path, json={"mode": "sign-in"}).status_code, 200)
        for _ in range(20):
            response = client.post("/v1/account/login", json={"email": "missing@example.test", "password": "wrong"})
            self.assertEqual(response.status_code, 401)
        blocked = client.post("/v1/account/login", json={"email": "Missing@example.test", "password": "wrong"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)
        self.assertEqual(client.post("/v1/account/login", json={"email": "next@example.test", "password": "wrong"}).status_code, 401)

    def client(self):
        client = TestClient(app, base_url="https://proofloop.example")
        self.addCleanup(client.close)
        return client

    def signup(self, client, email, invitation=""):
        result = client.post("/v1/account/signup", json={
            "email": email, "password": self.password, "name": "Sample Owner", "invitation": invitation,
        })
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def register_admin(self, client, email):
        token, _, _ = issue_admin_invitation(email, workspace="Hiring Lab")
        self.assertTrue(self.signup(client, email, token)["invitation_pending"])
        self.assertTrue(self.confirm(client, email)["invitation_accepted"])
        return client.get("/v1/account").json()

    def confirm(self, client, email):
        token = [row[2]["token"] for row in self.jobs() if row[0] == "verify_email" and row[1] == email][-1]
        result = client.post("/v1/account/verify", json={"token": token, "password": self.password})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def callback(self, client, mode, subject, email, invitation="", next_path=""):
        start = client.post("/v1/account/google/start", json={
            "mode": mode, "workspace": "Hiring Lab", "invitation": invitation, "next": next_path,
        })
        self.assertEqual(start.status_code, 200, start.text)
        url = urlsplit(start.json()["url"])
        self.assertEqual(url.netloc, "accounts.google.com")
        query = parse_qs(url.query)
        state = query["state"][0]
        self.assertEqual(query["redirect_uri"], ["https://proofloop.example/api/auth/callback/google"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertTrue(query["nonce"])
        self.assertIn("HttpOnly", start.headers["set-cookie"])
        self.assertIn("Path=/api/auth/callback/google", start.headers["set-cookie"])
        client.cookies.set(google_login.FLOW_COOKIE, state, path="/v1/auth/callback/google")
        with patch.object(google_login, "verify", return_value=(subject, email, "Google User")) as verify:
            response = client.get("/v1/auth/callback/google", params={"state": state, "code": "synthetic-code"}, follow_redirects=False)
            verify.assert_called_once()
        replay = client.get("/v1/auth/callback/google", params={"state": state, "code": "synthetic-code"}, follow_redirects=False)
        self.assertIn("cancelled", replay.headers["location"])
        return response

    def jobs(self):
        with store.db() as connection:
            return [(kind, recipient, json.loads(data), due, status) for kind, recipient, data, due, status in connection.execute(
                "SELECT kind, recipient, data, available_at, status FROM email_outbox ORDER BY available_at, id")]

    def test_google_signup_login_invite_and_safe_linking(self):
        owner = self.client()
        account = self.register_admin(owner, self.owner_email)
        unfamiliar = self.client()
        self.assertIn("existing_account", self.callback(unfamiliar, "sign-in", "owner-subject", self.owner_email).headers["location"])
        self.assertEqual(unfamiliar.get("/v1/account").status_code, 401)
        self.assertIn("link_mismatch", self.callback(owner, "link", "other", "other@example.test").headers["location"])
        result = self.callback(owner, "link", "owner-subject", self.owner_email)
        self.assertEqual(result.headers["location"], "/workspace?google=connected#profile")
        self.assertTrue(owner.get("/v1/account").json()["google_connected"])
        signed_in = self.client()
        self.assertEqual(self.callback(signed_in, "sign-in", "owner-subject", self.owner_email).headers["location"], "/workspace")
        self.assertEqual(signed_in.get("/v1/account").json()["id"], account["id"])
        resumed = "/practice?account=1&id=" + "a" * 32
        self.assertEqual(self.callback(self.client(), "sign-in", "owner-subject", self.owner_email,
                                       next_path=resumed).headers["location"], resumed)
        for target in ("/labs/session-compaction", "/games?room=ABC234"):
            self.assertEqual(self.callback(self.client(), "sign-in", "owner-subject", self.owner_email,
                                           next_path=target).headers["location"], target)
        self.assertEqual(self.callback(self.client(), "sign-in", "owner-subject", self.owner_email,
                                       next_path="https://outside.example").headers["location"], "/workspace")

        inv = owner.post("/v1/team/invitations", json={"email": "reviewer@example.test"}).json()
        self.assertTrue(inv["email_queued"])
        wrong = self.client()
        self.assertIn("bad_invite", self.callback(wrong, "sign-up", "wrong-subject", "wrong@example.test", inv["token"]).headers["location"])
        self.assertEqual(wrong.get("/v1/account").status_code, 401)
        reviewer = self.client()
        self.assertEqual(self.callback(reviewer, "sign-up", "reviewer-subject", "reviewer@example.test", inv["token"]).headers["location"], "/workspace")
        details = reviewer.get("/v1/account").json()
        self.assertEqual((details["role"], details["workspace_id"]), ("evaluator", account["workspace_id"]))
        self.assertEqual(reviewer.post("/v1/account/login", json={"email": details["email"], "password": self.password}).status_code, 401)
        self.assertEqual(sorted(row[0] for row in self.jobs()), ["team_invite", "verify_email", "welcome"])

    def test_google_signup_is_candidate_until_operator_invitation(self):
        account = self.client()
        response = self.callback(account, "sign-up", "candidate-subject", self.owner_email)
        self.assertEqual(response.headers["location"], "/workspace")
        user = account.get("/v1/account").json()
        self.assertEqual(user["role"], "candidate")
        self.assertEqual(account.get("/v1/admin/challenges").status_code, 403)

        token, workspace_id, _ = issue_admin_invitation(self.owner_email, workspace="Approved Hiring Lab")
        wrong = self.client()
        self.assertIn("bad_invite", self.callback(wrong, "sign-up", "wrong-subject", "wrong@example.test", token).headers["location"])
        approved = self.client()
        self.assertEqual(self.callback(approved, "sign-in", "candidate-subject", self.owner_email, token).headers["location"], "/workspace")
        profile = approved.get("/v1/account").json()
        self.assertEqual((profile["id"], profile["role"], profile["workspace_id"]), (user["id"], "admin", workspace_id))
        self.assertEqual(account.get("/v1/account").status_code, 401)
        self.assertEqual(approved.get("/v1/admin/challenges").status_code, 200)
        self.assertIn("bad_invite", self.callback(approved, "sign-in", "candidate-subject", self.owner_email, token).headers["location"])

    def test_google_rejects_unbound_callback(self):
        client = self.client()
        start = client.post("/v1/account/google/start", json={"mode": "sign-up"}).json()
        state = parse_qs(urlsplit(start["url"]).query)["state"][0]
        with patch.object(google_login, "verify") as verify:
            response = client.get("/v1/auth/callback/google", params={"state": state, "code": "x"}, follow_redirects=False)
        verify.assert_not_called()
        self.assertIn("cancelled", response.headers["location"])
        self.assertEqual(client.get("/v1/account").status_code, 401)

    def test_deployment_invitation_requires_the_existing_google_account_and_workspace(self):
        owner, other = self.client(), self.client()
        self.signup(owner, self.owner_email)
        self.confirm(owner, self.owner_email)
        self.callback(owner, "link", "owner-subject", self.owner_email)
        self.callback(other, "sign-up", "other-subject", "other@example.test")
        profile = owner.get("/v1/account").json()
        token = secrets.token_urlsafe(32)
        binding = f"{accounts.digest(token)}:{profile['id']}"
        expires = int(time.time()) + 600
        redeemer = self.client()

        env = "PROOFLOOP_INITIAL_ADMIN_INVITATION"
        with patch.dict(os.environ, {env: f"{binding}:other-workspace:{expires}"}):
            rejected = self.callback(redeemer, "sign-in", "owner-subject", self.owner_email, token)
            self.assertIn("bad_invite", rejected.headers["location"])
        with patch.dict(os.environ, {env: f"{binding}:{profile['workspace_id']}:{expires - 601}"}):
            rejected = self.callback(redeemer, "sign-in", "owner-subject", self.owner_email, token)
            self.assertIn("bad_invite", rejected.headers["location"])
        with patch.dict(os.environ, {env: f"{binding}:{profile['workspace_id']}:{expires}"}):
            plain = self.client()
            self.callback(plain, "sign-in", "owner-subject", self.owner_email)
            self.assertEqual(plain.get("/v1/account").json()["role"], "candidate")
            wrong = self.callback(redeemer, "sign-in", "other-subject", "other@example.test", token)
            self.assertIn("bad_invite", wrong.headers["location"])
            password = redeemer.post("/v1/account/login", json={"email": self.owner_email,
                                     "password": self.password, "invitation": token})
            self.assertEqual(password.status_code, 400)
            result = self.callback(redeemer, "sign-in", "owner-subject", self.owner_email, token)
            self.assertEqual(result.headers["location"], "/workspace")
            account = redeemer.get("/v1/account").json()
            self.assertEqual((account["id"], account["workspace_id"], account["role"]),
                             (profile["id"], profile["workspace_id"], "admin"))
            self.assertEqual(plain.get("/v1/account").status_code, 401)
            replay = self.callback(self.client(), "sign-in", "owner-subject", self.owner_email, token)
            self.assertIn("bad_invite", replay.headers["location"])

    def test_password_reset_rotates_sessions_and_tokens(self):
        owner, recovery = self.client(), self.client()
        self.signup(owner, self.owner_email)
        for email in ("not-an-account@example.test", self.owner_email):
            response = recovery.post("/v1/account/password/forgot", json={"email": email})
            self.assertEqual((response.status_code, response.json()), (202, {"ok": True}))
        token = next(row[2]["token"] for row in self.jobs() if row[0] == "password_reset")
        payload = {"token": token, "password": "my-new-password-123"}
        self.assertEqual(recovery.post("/v1/account/password/reset", json=payload).status_code, 200)
        self.assertEqual(owner.get("/v1/account").status_code, 401)
        self.assertEqual(recovery.post("/v1/account/password/reset", json=payload).status_code, 400)
        self.assertEqual(recovery.get("/v1/account").json()["email"], self.owner_email)

    def test_drive_queues_qr_near_check_in_and_deduplicates_receipts(self):
        owner = self.client()
        self.register_admin(owner, self.owner_email)
        now = int(time.time())
        opens, closes = now + 3600, now + 7200
        drive = owner.post("/v1/drives", data={"name": "Engineering & QA", "opens": iso(opens),
                           "closes": iso(closes), "challenge_ids": ["retry-scheduler"]},
                           files={"file": xlsx([("<Candidate>", "candidate@example.test", "", "")])})
        self.assertEqual(drive.status_code, 201, drive.text)
        drive_id = drive.json()["id"]
        invitation = next(row for row in self.jobs() if row[0] == "assessment_invite")
        self.assertEqual(invitation[3], opens - 900)
        self.assertEqual(next(row for row in self.jobs() if row[0] == "evaluator_summary")[3], closes + 20 * 60)
        email = notifications.render(invitation[0], invitation[2])
        self.assertIn("Start before", email["text"])
        self.assertIn("Engineering &amp; QA", email["html"])
        self.assertIn("&lt;Candidate&gt;", email["html"])
        self.assertIn("/join#code=", email["text"])
        self.assertTrue(base64.b64decode(email["attachments"][0]["content"]).startswith(b"\x89PNG"))
        self.assertIn("cid:" + email["attachments"][0]["content_id"], email["html"])
        self.assertIn("https://proofloop.example/mail/notebook.png", email["html"])
        welcome = notifications.render("welcome", {"name": "Example Candidate", "workspace": "Personal practice"})
        self.assertIn("https://proofloop.example/mail/workbench.png", welcome["html"])
        self.assertIn("max-width:680px", welcome["html"])

        record = initial(TEMPLATES[0], "<Candidate>")
        store.create_session(record)
        record["stage"] = "complete"
        with store.db() as connection:
            connection.execute("UPDATE drive_invites SET session_id = ? WHERE drive_id = ?", (record["id"], drive_id))
        self.assertTrue(store.save_session(record, notify_completion=True))
        self.assertTrue(store.save_session(record, notify_completion=True))
        self.assertEqual(sum(row[0] == "candidate_complete" for row in self.jobs()), 1)
        self.assertEqual(self.client().post("/v1/internal/notifications").status_code, 401)

    def test_resend_scope_due_jobs_and_idempotency(self):
        with patch.dict(os.environ, {"RESEND_FROM": "ProofLoop <onboarding@resend.dev>", "RESEND_TEST_RECIPIENT": self.owner_email}):
            self.signup(self.client(), self.owner_email)
            self.signup(self.client(), "outside@example.test")
            self.assertEqual(len(self.jobs()), 1)
            delivered = []
            live_client = httpx.Client
            transport = httpx.MockTransport(lambda req: delivered.append(req) or httpx.Response(200, json={"id": "synthetic-delivery"}))
            with patch.object(notifications.httpx, "Client", side_effect=lambda **kwargs: live_client(transport=transport, **kwargs)):
                self.assertEqual(notifications.drain(), 1)
                self.assertEqual(notifications.drain(), 0)
            self.assertEqual(json.loads(delivered[0].content)["to"], [self.owner_email])
            self.assertEqual(len(delivered[0].headers["idempotency-key"]), len("proofloop/") + 64)
            self.assertEqual(self.jobs()[0][4], "sent")

    def test_workspace_keys_are_encrypted_isolated_and_pinned(self):
        owner, outsider, learner = [self.client() for _ in range(3)]
        self.register_admin(owner, self.owner_email)
        self.register_admin(outsider, "other@example.test")
        self.signup(learner, "student@example.test")
        route = "/v1/admin/models"
        self.assertEqual(learner.get(route).status_code, 403)
        key = "gsk_" + secrets.token_hex(24)
        model = "openai/gpt-oss-20b"
        body = dict(action="save", revision=0, model=model, key=key)
        from api import provider_settings
        with patch.dict(os.environ, PROOFLOOP_AI_KEY_SECRET=secrets.token_hex(32)), patch.object(provider_settings, "verify") as verify:
            self.assertEqual(learner.put(route, json=body).status_code, 403)
            response = owner.put(route, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(key, response.text)
            verify.assert_called_once_with(model, key)
            self.assertEqual(outsider.get(route).json()["suffix"], "")
            self.assertEqual(owner.put(route, json=body).status_code, 409)
            with store.db() as connection:
                workspace, encrypted = connection.execute("SELECT workspace_id, encrypted FROM workspace_ai WHERE encrypted <> ''").fetchone()
            self.assertNotIn(key, encrypted)
            self.assertEqual(provider_settings.resolve(workspace), (model, key))
            self.assertEqual(owner.put(route, json=dict(action="reset", revision=1)).status_code, 200)
            self.assertEqual(owner.get(route).json()["suffix"], "")

    def test_rejected_identity_ends_attempt_before_start(self):
        owner, learner = self.client(), self.client()
        self.register_admin(owner, self.owner_email)
        invitation = owner.post("/v1/assessments", json=dict(
            name="Ben Learner", email="ben@example.test", challenge_id="retry-scheduler")).json()
        code = owner.get("/v1/drives/" + invitation["id"]).json()["roster"][0]["code"]
        with patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"}):
            attempt = learner.post("/v1/check-in/begin", json={"code": code}).json()
        sid = attempt["session"]["id"]
        access = {"X-Session-Key": attempt["access"]}
        browser = {"client": str(uuid.uuid4()), "consent": True, "camera": True, "fullscreen": True,
                   "visible": True, "lighting_ok": True, **checks(), "face_distance": 0.7}
        learner.post("/v1/sessions/" + sid + "/proctor/ready", headers=access, json=browser)
        rejected = owner.put("/v1/evaluation/" + sid + "/identity", json={"decision": "rejected", "reason": "Different person on ID"})
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["stage"], "disqualified")
        self.assertNotIn("pass", learner.post("/v1/sessions/" + sid + "/proctor/ready", headers=access, json=browser).json())

    def proctored_invite(self, owner, learner, email):
        invitation = owner.post("/v1/assessments", json=dict(
            name="Cara Learner", email=email, challenge_id="retry-scheduler")).json()
        code = owner.get("/v1/drives/" + invitation["id"]).json()["roster"][0]["code"]
        with patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"}):
            attempt = learner.post("/v1/check-in/begin", json={"code": code}).json()
        browser = {"client": str(uuid.uuid4()), "consent": True, "camera": True, "fullscreen": True,
                   "visible": True, "lighting_ok": True, **checks()}
        return attempt["session"]["id"], {"X-Session-Key": attempt["access"]}, browser

    def test_review_privacy_identity_timing_and_evidence_rules(self):
        owner, learner = self.client(), self.client()
        self.register_admin(owner, self.owner_email)
        sid, access, browser = self.proctored_invite(owner, learner, "cara@example.test")
        path, review = "/v1/sessions/" + sid, "/v1/evaluation/" + sid
        # An identity the browser verified cannot be overridden from the check-in form.
        started = learner.post(path + "/proctor/ready", headers=access, json=browser).json()
        self.assertEqual(owner.put(review + "/identity", json={"decision": "rejected", "reason": "Second thoughts"}).status_code, 409)
        access["X-ProofLoop-Proctor"] = started["pass"]
        incident = {"id": str(uuid.uuid4()), "kind": "phone_visible"}
        learner.post(path + "/proctor/incident", headers=access, json=incident)
        cleared = owner.put(review + "/incidents/" + incident["id"] + "/review",
                            json={"decision": "cleared", "reason": "It was a calculator", "version": 0})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(cleared.json()["proctor"]["flags"], 0)
        candidate_view = json.dumps(learner.get(path, headers=access).json())
        self.assertNotIn("voided", candidate_view)
        self.assertNotIn(self.owner_email.split("@")[0], candidate_view)

        # The ID review wait never expires the attempt, and approval leaves time to start.
        sid2, access2, browser2 = self.proctored_invite(owner, learner, "dan@example.test")
        learner.post("/v1/sessions/" + sid2 + "/proctor/ready", headers=access2, json={**browser2, "face_distance": 0.7})
        record = store.get("sessions", sid2)
        record["deadline"] = time.time() - 5
        store.save_session(record)
        self.assertEqual(learner.get("/v1/sessions/" + sid2, headers=access2).json()["stage"], "setup")
        approved = owner.put("/v1/evaluation/" + sid2 + "/identity", json={"decision": "approved", "reason": "Matches the ID"})
        self.assertGreater(approved.json()["deadline"], time.time() + 600)
        self.assertEqual(learner.post("/v1/sessions/" + sid2 + "/proctor/ready", headers=access2,
                                      json=browser2).json()["session"]["stage"], "build")

        # A rejected identity shows the candidate a fixed reason, never the reviewer's note.
        sid3, access3, browser3 = self.proctored_invite(owner, learner, "eve@example.test")
        learner.post("/v1/sessions/" + sid3 + "/proctor/ready", headers=access3, json={**browser3, "face_distance": 0.7})
        owner.put("/v1/evaluation/" + sid3 + "/identity", json={"decision": "rejected", "reason": "Private reviewer note"})
        rejected_view = json.dumps(learner.get("/v1/sessions/" + sid3, headers=access3).json())
        self.assertNotIn("Private reviewer note", rejected_view)
        self.assertIn("Your identity could not be verified.", rejected_view)

        # Evidence stays while an appeal is open, and deletion returns the refreshed scorecard.
        learner.post("/v1/sessions/" + sid3 + "/appeal", headers=access3,
                     json={"reason": "That is my own passport photo from five years ago."})
        self.assertEqual(owner.delete("/v1/evaluation/" + sid3 + "/evidence").status_code, 409)
        version = owner.get("/v1/evaluation/" + sid3).json()["session_revision"]
        owner.put("/v1/evaluation/" + sid3 + "/appeal", json={"decision": "upheld", "reason": "Different person", "version": version})
        deleted = owner.delete("/v1/evaluation/" + sid3 + "/evidence")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertIn("session_revision", deleted.json())
        self.assertFalse(any(row.get("has_image") for row in deleted.json()["events"]))

    def test_late_rejection_can_still_be_appealed(self):
        owner, learner = self.client(), self.client()
        self.register_admin(owner, self.owner_email)
        sid, access, browser = self.proctored_invite(owner, learner, "fay@example.test")
        record = store.get("sessions", sid)
        record.update(stage="complete", ended_at=time.time() - 20 * 86400)
        record["events"].append(dict(type="Phone", incident_kind="phone_visible", at=time.time()))
        store.save_session(record)
        version = owner.get("/v1/evaluation/" + sid).json()["session_revision"]
        owner.put("/v1/evaluation/" + sid + "/decision", json=dict(action="reject", reason="Phone in use", version=version))
        appeal = learner.post("/v1/sessions/" + sid + "/appeal", headers=access,
                              json={"reason": "The rejection arrived today; that was my calculator."})
        self.assertEqual(appeal.status_code, 200, appeal.text)

    def test_flagged_attempt_decision_is_scoped_atomic_and_final(self):
        owner, outsider, learner = [self.client() for _ in range(3)]
        self.register_admin(owner, self.owner_email)
        self.register_admin(outsider, "elsewhere@example.test")
        for action in ("retest", "reject", "clear"):
            invitation = owner.post("/v1/assessments", json=dict(
                name="Learner", email=action+"@example.test", challenge_id="retry-scheduler")).json()
            code = owner.get("/v1/drives/"+invitation["id"]).json()["roster"][0]["code"]
            result = learner.post("/v1/check-in/begin", json={"code":code}).json()
            sid = result["session"]["id"]
            path = "/v1/evaluation/" + sid
            record = store.get("sessions", sid)
            record.update(stage="complete", ended_at=time.time())
            record["events"].append(dict(type="Phone", incident_kind="phone_visible", at=time.time()))
            store.save_session(record)
            detail = owner.get(path).json()
            self.assertTrue(detail["review_required"])
            body = dict(action=action, reason="Private evidence checked", version=detail["session_revision"])
            self.assertEqual(outsider.put(path+"/decision", json=body).status_code, 404)
            response = owner.put(path+"/decision", json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(response.json()["review_required"])
            self.assertEqual(owner.put(path+"/decision", json=body).status_code, 409)
            from api.main import view
            self.assertNotIn(body["reason"], json.dumps(view(store.get("sessions", sid))))
            if action == "retest":
                fresh = response.json()["decision"]["replacement"]
                seat = owner.get("/v1/drives/"+fresh).json()["roster"][0]
                self.assertNotEqual(seat["code"], code)
                new = learner.post("/v1/check-in/begin", json={"code":seat["code"]}).json()["session"]
                self.assertNotEqual(new["id"], sid)
                self.assertEqual(len(owner.get("/v1/evaluation", params={"drive_id":invitation["id"]}).json()), 2)

    def test_proctoring_review_dashboard_appeal_and_evidence_deletion(self):
        owner, outsider, learner = [self.client() for _ in range(3)]
        self.register_admin(owner, self.owner_email)
        self.register_admin(outsider, "elsewhere-proctor@example.test")
        invitation = owner.post("/v1/assessments", json=dict(
            name="Ana Learner", email="ana@example.test", challenge_id="retry-scheduler")).json()
        code = owner.get("/v1/drives/" + invitation["id"]).json()["roster"][0]["code"]
        with patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"}):
            attempt = learner.post("/v1/check-in/begin", json={"code": code}).json()
        sid = attempt["session"]["id"]
        path = "/v1/sessions/" + sid
        access = {"X-Session-Key": attempt["access"]}
        browser = {"client": str(uuid.uuid4()), "consent": True, "camera": True, "fullscreen": True,
                   "visible": True, "lighting_ok": True, **checks(), "face_distance": 0.55, "liveness": True,
                   "id_name_match": True}
        waiting = learner.post(path + "/proctor/ready", headers=access, json=browser)
        self.assertEqual(waiting.status_code, 200, waiting.text)
        # An ID that needs review blocks the start: no pass, no timer, still in setup.
        self.assertNotIn("pass", waiting.json())
        self.assertEqual(waiting.json()["session"]["stage"], "setup")
        self.assertEqual(waiting.json()["session"]["proctor"]["identity"], "review")
        self.assertEqual(learner.post(path + "/run", headers=access).status_code, 423)
        again = learner.post(path + "/proctor/ready", headers=access, json={**browser, "face_distance": 0.1})
        self.assertNotIn("pass", again.json(), "new photos must not bypass the pending review")
        polled = learner.post(path + "/proctor/waiting", headers=access, json={"client": browser["client"]})
        self.assertEqual(polled.json()["proctor"]["identity"], "review")

        live = owner.get("/v1/proctoring/live").json()["attempts"]
        self.assertEqual([row["id"] for row in live], [sid])
        self.assertTrue(live[0]["connected"])
        self.assertEqual(live[0]["identity"], "review")
        self.assertEqual(live[0]["candidate_email"], "ana@example.test")
        self.assertEqual(outsider.get("/v1/proctoring/live").json()["attempts"], [])

        review = "/v1/evaluation/" + sid
        self.assertEqual(outsider.put(review + "/identity", json={"decision": "approved", "reason": "Matches ID"}).status_code, 404)
        approved = owner.put(review + "/identity", json={"decision": "approved", "reason": "Matches ID photo"})
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(owner.put(review + "/identity", json={"decision": "rejected", "reason": "Changed mind"}).status_code, 409)
        self.assertEqual(learner.post(path + "/proctor/waiting", headers=access,
                                      json={"client": browser["client"]}).json()["proctor"]["identity"], "approved")
        ready = learner.post(path + "/proctor/ready", headers=access, json=browser)
        self.assertEqual(ready.json()["session"]["stage"], "build", ready.text)
        access["X-ProofLoop-Proctor"] = ready.json()["pass"]
        setup_photos = [row for row in owner.get(review).json()["events"] if row.get("setup_photo")]
        self.assertEqual(len(setup_photos), 4, "approval must not store a second set of photos")

        frame = {"screen": photo(size=(640, 400)), "camera": photo(size=(240, 180))}
        self.assertEqual(learner.post(path + "/proctor/frame", headers=access, json=frame).status_code, 204)
        live_image = "/v1/proctoring/live/" + sid + "/screen.jpg"
        shown = owner.get(live_image)
        self.assertEqual(shown.status_code, 200)
        self.assertEqual(shown.headers["content-type"], "image/jpeg")
        self.assertEqual(shown.headers["cache-control"], "private, no-store")
        self.assertEqual(outsider.get(live_image).status_code, 404)
        self.assertEqual(learner.get(live_image).status_code, 403)
        self.assertIsNotNone(owner.get("/v1/proctoring/live").json()["attempts"][0]["frame_at"])
        self.assertEqual(learner.post(path + "/proctor/frame", headers=access,
                                      json={"screen": base64.b64encode(b"not a jpeg").decode()}).status_code, 422)

        now = time.time()
        for index in range(6):
            incident = {"id": str(uuid.uuid4()), "kind": "phone_visible", "image": photo()}
            with patch("time.time", return_value=now + index * 10):
                result = learner.post(path + "/proctor/incident", headers=access, json=incident).json()["session"]
        self.assertEqual(result["stage"], "disqualified")

        report = owner.get(review + "/security-report").json()
        self.assertTrue(report["terminated"])
        self.assertEqual(report["warnings"], 6)
        self.assertEqual(report["by_kind"]["phone_visible"]["count"], 6)
        self.assertEqual([row["warning"] for row in report["timeline"] if row["kind"] == "phone_visible"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(report["identity"]["state"], "approved")
        self.assertEqual(outsider.get(review + "/security-report").status_code, 404)

        self.assertEqual(learner.post(path + "/appeal", headers=access, json={"reason": "too short"}).status_code, 422)
        appeal = learner.post(path + "/appeal", headers=access,
                              json={"reason": "The phone detected was a black wallet on my desk, not a phone."})
        self.assertEqual(appeal.status_code, 200, appeal.text)
        self.assertEqual(learner.post(path + "/appeal", headers=access,
                                      json={"reason": "Submitting the same appeal a second time."}).status_code, 409)
        version = owner.get(review).json()["session_revision"]
        resolved = owner.put(review + "/appeal", json={"decision": "overturned", "reason": "Clip shows a wallet", "version": version})
        self.assertEqual(resolved.status_code, 200, resolved.text)
        self.assertEqual(resolved.json()["decision"]["action"], "retest")

        deleted = owner.delete(review + "/evidence")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertGreaterEqual(deleted.json()["deleted"], 6)
        events = owner.get(review).json()["events"]
        self.assertTrue(any(row["type"] == "Evidence deleted" for row in events))
        self.assertEqual(owner.get(review + "/incidents/" + incident["id"] + "/image").status_code, 404)

    def test_phone_incident_alert_is_scoped_deduplicated_and_rechecks_staff(self):
        owner, evaluator, revoked, candidate, outsider = [self.client() for _ in range(5)]
        self.register_admin(owner, self.owner_email)
        self.register_admin(outsider, "other-workspace@example.test")
        reviewer_email = "reviewer@example.test"
        revoked_email = "revoked-reviewer@example.test"
        for staff_browser, email in ((evaluator, reviewer_email), (revoked, revoked_email)):
            token = owner.post("/v1/team/invitations", json={"email": email}).json()["token"]
            self.signup(staff_browser, email, token)
            self.confirm(staff_browser, email)
            member = staff_browser.get("/v1/account").json()
        invitation = owner.post("/v1/assessments", json={
            "name": "Private candidate name", "email": "candidate@example.test", "challenge_id": "retry-scheduler",
        }).json()
        roster = owner.get("/v1/drives/" + invitation["id"]).json()["roster"]
        with patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"}):
            attempt = candidate.post("/v1/check-in/begin", json={"code": roster[0]["code"]}).json()
        key = attempt["session"]["id"]
        path = "/v1/sessions/" + key + "/proctor"
        access = {"X-Session-Key": attempt["access"]}
        ready = candidate.post(path + "/ready", headers=access, json={
            "client": str(uuid.uuid4()), "consent": True, "camera": True,
            "fullscreen": True, "visible": True, "lighting_ok": True, **checks(),
        }).json()
        access["X-ProofLoop-Proctor"] = ready["pass"]
        payload = {"id": str(uuid.uuid4()), "kind": "phone_visible"}
        for _ in range(2):
            result = candidate.post(path + "/incident", headers=access, json=payload)
            self.assertEqual(result.status_code, 200, result.text)
            # A phone is a counted warning. The replayed delivery must not add a second one.
            self.assertEqual(result.json()["session"]["proctor"]["flags"], 1)
        alerts = [row for row in self.jobs() if row[0] == "phone_review"]
        self.assertCountEqual([row[1] for row in alerts], [reviewer_email, revoked_email])
        self.assertEqual(set(alerts[0][2]), {"workspace_id", "drive_id"})
        self.assertTrue(evaluator.get("/v1/evaluation/" + key).json()["phone_review"])
        self.assertEqual(outsider.get("/v1/evaluation/" + key).status_code, 404)
        self.assertEqual(owner.delete("/v1/team/members/" + member["id"]).status_code, 204)

        url = f"/v1/evaluation/{key}/incidents/{payload['id']}/review"
        decision = dict(decision="escalated", reason="Additional evidence requested", version=0)
        self.assertEqual(outsider.put(url, json=decision).status_code, 404)
        self.assertEqual(revoked.put(url, json=decision).status_code, 401)
        self.assertEqual(evaluator.put(url, json=decision).json()["escalations"], 1)
        self.assertEqual(owner.put(url, json=decision).status_code, 409)
        result = owner.put(url, json={**decision, "decision": "cleared", "version": 1}).json()
        self.assertEqual(result["escalations"], 0)
        self.assertEqual(result["pending_reviews"], 0)
        self.assertNotIn("Additional evidence requested", candidate.get("/v1/sessions/" + key, headers=access).text)
        delivered = []
        live_client = httpx.Client
        transport = httpx.MockTransport(lambda req: delivered.append(json.loads(req.content)) or
                                        httpx.Response(200, json={"id": "synthetic-delivery"}))
        with patch.object(notifications.httpx, "Client", side_effect=lambda **kwargs: live_client(transport=transport, **kwargs)):
            notifications.drain()
        messages = [mail for mail in delivered if mail["subject"] == "Assessment incident needs review"]
        self.assertEqual([mail["to"] for mail in messages], [[reviewer_email]])
        self.assertIn("/workspace?view=scorecards&drive=" + invitation["id"], messages[0]["text"])
        self.assertNotIn("Private candidate name", messages[0]["html"])
        self.assertNotIn("attachments", messages[0])

    def test_evaluator_invitation_delivery_requires_active_issuer(self):
        owner = self.client()
        account = self.register_admin(owner, self.owner_email)
        active = "active@example.test"
        revoked = "revoked@example.test"
        delivered = []
        live_client = httpx.Client
        transport = httpx.MockTransport(lambda req: delivered.append(json.loads(req.content)) or
                                        httpx.Response(200, json={"id": "synthetic-delivery"}))
        with patch.object(notifications.httpx, "Client", side_effect=lambda **kwargs: live_client(transport=transport, **kwargs)):
            self.assertEqual(owner.post("/v1/team/invitations", json={"email": active}).status_code, 201)
            notifications.drain()
            self.assertEqual(owner.post("/v1/team/invitations", json={"email": revoked}).status_code, 201)
            with store.db() as connection:
                connection.execute(store.sql("DELETE FROM staff_grants WHERE user_id = ?"), (account["id"],))
            notifications.drain()
        invite = next(message for message in delivered if message["to"] == [active])
        self.assertIn("/sign-up#invite=", invite["text"])
        self.assertFalse(any(message["to"] == [revoked] for message in delivered))
        self.assertEqual({row[1]: row[4] for row in self.jobs() if row[0] == "team_invite"},
                         {active: "sent", revoked: "skipped"})

    def test_password_signup_is_unverified_until_the_link_is_opened(self):
        learner = self.client()
        typed = "Claim your prize at evil.example"
        created = learner.post("/v1/account/signup", json={"email": "learner@example.test", "password": self.password,
                                                            "name": typed})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertFalse(created.json()["email_verified"])
        self.assertFalse(learner.get("/v1/account").json()["email_verified"])
        (kind, recipient, data, _, _), = self.jobs()
        self.assertEqual((kind, recipient, set(data)), ("verify_email", "learner@example.test", {"token"}))
        for message in (notifications.render(kind, data), notifications.render("welcome", {})):
            self.assertNotIn("evil.example", message["subject"] + message["html"] + message["text"])
        self.assertIn("/verify-email#token=", notifications.render(kind, data)["text"])
        self.assertEqual(learner.post("/v1/account/google/start", json={"mode": "link"}).status_code, 403)
        for _ in range(2):
            self.assertTrue(learner.post("/v1/account/verify/resend").json()["queued"])
        tokens = [row[2]["token"] for row in self.jobs() if row[0] == "verify_email"]
        self.assertEqual(len(tokens), 3)
        # A resend leaves the first email working.
        confirmed = self.client()
        self.assertEqual(confirmed.post("/v1/account/verify", json={"token": data["token"]}).status_code, 422)
        self.assertEqual(confirmed.post("/v1/account/verify", json={"token": data["token"], "password": "A fresh password from the owner"}).json(),
                         {"verified": True, "invitation_accepted": None})
        self.assertTrue(confirmed.get("/v1/account").json()["email_verified"])
        self.assertEqual(learner.get("/v1/account").status_code, 401)
        self.assertEqual(learner.post("/v1/account/login", json={
            "email": "learner@example.test", "password": self.password}).status_code, 401)
        self.assertEqual(learner.post("/v1/account/login", json={
            "email": "learner@example.test", "password": "A fresh password from the owner"}).status_code, 200)
        for token in tokens:
            self.assertEqual(learner.post("/v1/account/verify", json={"token": token, "password": self.password}).status_code, 400)
        self.assertFalse(learner.post("/v1/account/verify/resend").json()["queued"])
        self.assertEqual(learner.post("/v1/account/verify/resend").status_code, 429)
        self.assertEqual(learner.post("/v1/account/google/start", json={"mode": "link"}).status_code, 200)

    def test_unverified_account_defers_staff_invitation_until_verified(self):
        owner, member = self.client(), self.client()
        self.register_admin(owner, self.owner_email)
        self.signup(member, "member@example.test")
        token = owner.post("/v1/team/invitations", json={"email": "member@example.test"}).json()["token"]
        login = {"email": "member@example.test", "password": self.password}
        self.assertEqual(member.post("/v1/account/login", json={**login, "invitation": "x" * 43}).status_code, 400)
        deferred = member.post("/v1/account/login", json={**login, "invitation": token}).json()
        self.assertEqual((deferred["role"], deferred["invitation_pending"]), ("candidate", True))
        self.assertEqual(member.get("/v1/team").status_code, 403)
        self.assertTrue(self.confirm(member, "member@example.test")["invitation_accepted"])
        self.assertEqual(member.get("/v1/account").json()["role"], "evaluator")

    def test_existing_and_local_accounts_are_verified(self):
        with store.db() as connection:
            connection.execute("INSERT INTO workspaces VALUES ('legacy-space', 'Personal practice')")
            connection.execute("INSERT INTO users VALUES ('legacy', 'legacy-space', 'candidate', 'legacy@example.test', 'Legacy', ?)",
                               (accounts.PASSWORDS.hash(self.password),))
        legacy = self.client()
        signed_in = legacy.post("/v1/account/login", json={"email": "legacy@example.test", "password": self.password})
        self.assertTrue(signed_in.json()["email_verified"])
        with patch.dict(os.environ, {"RESEND_API_KEY": ""}):
            self.assertTrue(self.signup(self.client(), "local@example.test")["email_verified"])
        self.assertEqual(self.jobs(), [])

    def test_password_reset_verifies_and_keeps_recent_links(self):
        owner, recovery = self.client(), self.client()
        self.signup(owner, self.owner_email)
        for _ in range(3):
            self.assertEqual(recovery.post("/v1/account/password/forgot", json={"email": self.owner_email}).status_code, 202)
        first = next(row[2]["token"] for row in self.jobs() if row[0] == "password_reset")
        reset = recovery.post("/v1/account/password/reset", json={"token": first, "password": "my-new-password-123"})
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertTrue(recovery.get("/v1/account").json()["email_verified"])

    def test_limits_are_per_client_and_only_proxy_can_name_it(self):
        def peer(**headers):
            return type("Peer", (), {"headers": headers, "client": type("Host", (), {"host": "10.0.0.9"})})()
        self.assertEqual(accounts.client_ip(peer(**{"X-ProofLoop-Client": "203.0.113.5"})), "10.0.0.9")
        with patch.dict(os.environ, {"PROOFLOOP_PROXY_TOKEN": "proxy-secret"}):
            self.assertEqual(accounts.client_ip(peer(**{"X-ProofLoop-Client": "203.0.113.5", "X-ProofLoop-Proxy": "wrong"})), "10.0.0.9")
            self.assertEqual(accounts.client_ip(peer(**{"X-ProofLoop-Client": "203.0.113.5", "X-ProofLoop-Proxy": "proxy-secret"})),
                             "203.0.113.5")
        owner, attacker = self.client(), self.client()
        self.signup(owner, self.owner_email)
        # Spoofed client headers without the proxy token do not reset the limit.
        for index in range(20):
            wrong = attacker.post("/v1/account/login", json={"email": self.owner_email, "password": "wrong"},
                                  headers={"X-ProofLoop-Client": f"198.51.100.{index}"})
            self.assertEqual(wrong.status_code, 401)
        self.assertEqual(attacker.post("/v1/account/login", json={"email": self.owner_email, "password": "wrong"}).status_code, 429)
        with patch.dict(os.environ, {"PROOFLOOP_PROXY_TOKEN": "proxy-secret"}):
            via = {"X-ProofLoop-Proxy": "proxy-secret"}
            self.assertEqual(attacker.post("/v1/account/login", json={"email": self.owner_email, "password": "wrong"},
                                           headers={**via, "X-ProofLoop-Client": "testclient"}).status_code, 429)
            mine = owner.post("/v1/account/login", json={"email": self.owner_email, "password": self.password},
                              headers={**via, "X-ProofLoop-Client": "192.0.2.44"})
            self.assertEqual(mine.status_code, 200, mine.text)
            for _ in range(5):
                attacker.post("/v1/account/password/forgot", json={"email": self.owner_email},
                              headers={**via, "X-ProofLoop-Client": "198.51.100.1"})
            mine = owner.post("/v1/account/password/forgot", json={"email": self.owner_email},
                              headers={**via, "X-ProofLoop-Client": "192.0.2.44"})
            self.assertEqual(mine.status_code, 202)
