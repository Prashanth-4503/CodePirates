import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import accounts, notifications, operations, store
from api.main import app


class PilotRequests(unittest.TestCase):
    request = dict(email="Team@Example.test", organization="Test Company", size_band="26–100", audience="training")
    inbox = "/v1/operations/pilots"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db = patch.multiple(store, SQLITE_PATH=Path(directory.name) / "pilot.sqlite", DATABASE_URL="")
        db.start()
        self.addCleanup(db.stop)
        env = patch.dict(os.environ, PROOFLOOP_PROXY_TOKEN="", PROOFLOOP_OPERATOR_ACCOUNT_ID="operator")
        env.start()
        self.addCleanup(env.stop)
        store.initialize()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def authorize(self):
        token = "t" * 43
        with store.db() as conn:
            conn.execute("INSERT INTO users VALUES ('operator', 'w', 'admin', 'ops@example.test', 'Operator', '')")
            conn.execute("INSERT INTO operator_sessions VALUES (?, 'operator', ?)", (accounts.digest(token), int(time.time()) + 60))
        self.client.cookies.set(operations.COOKIE, token)

    def test_operators_only_and_updates_do_not_grant_access(self):
        for email in ("Team@Example.test", "team@example.test"):
            response = self.client.post("/v1/pilots", json={**self.request, "email": email})
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json(), {"received": True})
        change = {"status": "contacted", "version": 1}
        self.assertEqual(self.client.get(self.inbox).status_code, 401)
        self.assertEqual(self.client.put(self.inbox + "/1", json=change).status_code, 401)
        self.authorize()
        page = self.client.get(self.inbox)
        self.assertIn("no-store", page.headers["cache-control"])
        item, = page.json()["items"]
        self.assertEqual(item["email"], "team@example.test")
        path = self.inbox + "/" + item["id"]
        self.assertEqual(self.client.put(path, json=change).status_code, 200)
        self.assertEqual(self.client.put(path, json=change).status_code, 409)
        self.assertEqual(self.client.get(self.inbox).json()["items"], [])
        self.assertEqual(self.client.get(self.inbox + "?status=contacted").json()["items"][0]["version"], 2)
        self.assertEqual(self.client.put(path, json=dict(status="closed", version=2)).status_code, 200)
        with store.db() as conn:
            for table in ["email_outbox", "client_workspaces", "staff_invitations"]:
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_limits_and_validation(self):
        for invalid in [dict(email="fake@bad..test"), dict(organization="  "), dict(audience="unknown"),
                        dict(size_band="0"), dict(status="closed"), dict(organization="Bad\u202eName")]:
            self.assertEqual(self.client.post("/v1/pilots", json={**self.request, **invalid}).status_code, 422)
        for i in range(4):
            res = self.client.post("/v1/pilots", json=self.request)
            self.assertEqual(res.status_code, 202 if i < 3 else 429)
        for i in range(5):
            res = self.client.post("/v1/pilots", json={**self.request, "email": f"team{i}@example.test"})
            self.assertEqual(res.status_code, 202 if i < 4 else 429)

    def test_new_requests_notify_the_operator_with_escaped_details(self):
        live = {"RESEND_API_KEY": "tests-only", "RESEND_FROM": "ProofLoop <team@proofloop.example>",
                "PROOFLOOP_APP_ORIGIN": "https://proofloop.example"}
        hostile = {**self.request, "organization": "<b>Acme & Co</b>"}
        with patch.dict(os.environ, live):
            self.assertEqual(self.client.post("/v1/pilots", json=hostile).status_code, 202)
            with store.db() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0], 0)
            self.authorize()
            self.assertEqual(self.client.post("/v1/pilots", json=hostile).status_code, 202)
            self.assertEqual(self.client.post("/v1/pilots", json={**hostile, "size_band": "501+"}).status_code, 202)
            with patch.dict(os.environ, PROOFLOOP_DEMO_INBOX="Demos@Example.test"):
                self.assertEqual(self.client.post("/v1/pilots", json={**hostile, "email": "lead@example.test"}).status_code, 202)
            with store.db() as conn:
                jobs = conn.execute("SELECT kind, recipient, data FROM email_outbox ORDER BY recipient").fetchall()
        self.assertEqual([(kind, recipient) for kind, recipient, _ in jobs],
                         [("pilot_request", "demos@example.test"), ("pilot_request", "ops@example.test")])
        with patch.dict(os.environ, live):
            message = notifications.render("pilot_request", json.loads(jobs[0][2]))
        self.assertIn("&lt;b&gt;Acme &amp; Co&lt;/b&gt;", message["html"])
        self.assertNotIn("<b>Acme", message["html"])
        self.assertIn("Work email: lead@example.test", message["text"])
