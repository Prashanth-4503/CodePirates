import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from api import cache, drives, store
from api.main import challenges


class ChallengeCacheTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.multiple(store, DATABASE_URL="", SQLITE_PATH=Path(directory) / "catalog.sqlite"))
        store.initialize()
        cached = {}

        def exchange(kind, identity, value=None, ttl=0):
            key = kind, tuple(identity)
            if ttl:
                cached[key] = value
                return None
            return cached.get(key)

        self.enterContext(patch.object(cache, "enabled", return_value=True))
        self.enterContext(patch.object(cache, "exchange", side_effect=exchange))

    def test_catalog_reuses_public_payload_and_invalidates_on_unpublish(self):
        first = challenges()
        self.assertTrue(first)
        self.assertTrue(all("hidden" not in case for problem in first for case in problem["cases"]))
        with patch.object(store, "collection", side_effect=AssertionError("Re-read the catalog")):
            self.assertEqual(challenges(), first)

        problem = store.get("challenges", first[0]["id"])
        store.write_challenge({**problem, "published": False})
        refreshed = challenges()
        self.assertNotIn(problem["id"], {item["id"] for item in refreshed})
        with patch.object(cache, "enabled", return_value=False):
            self.assertEqual(challenges(), refreshed)

    def test_two_invites_share_one_snapshot_and_invalid_codes_still_fail(self):
        problem = store.collection("challenges")[0]
        encoded = drives.freeze({problem["id"]: problem})
        candidate = {"name": "Test candidate", "email": "", "department": "", "external_id": ""}
        with store.db() as connection:
            connection.execute("INSERT INTO workspaces (id, name) VALUES ('workspace', 'Hiring Lab')")
            connection.execute("INSERT INTO drives (id, workspace_id, name, opens, closes, challenges) "
                               "VALUES ('event', 'workspace', 'Round', 0, 100, ?)", (encoded,))
            codes = [drives.add_invite(connection, "event", candidate, problem["id"]) for _ in range(2)]
            reads = Counter()

            def trace(query):
                if "SELECT challenges FROM drives" in query:
                    reads["pool"] += 1

            connection.set_trace_callback(trace)
            for code in codes:
                _, row = drives.find_invite(connection, code)
                pool = drives.problem_pool(connection, row[1], row[0])
                self.assertEqual(pool, json.loads(encoded))
            self.assertEqual(reads["pool"], 1)
            with self.assertRaises(HTTPException) as rejected:
                drives.find_invite(connection, "invalid")
            self.assertEqual(rejected.exception.status_code, 404)
            with patch.object(cache, "exchange", return_value=None):
                self.assertEqual(drives.problem_pool(connection, "workspace", "event"), json.loads(encoded))
            self.assertEqual(reads["pool"], 2)
