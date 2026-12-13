import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import httpx

from api import intelligence as ai
from api import main


def limited(delay):
    return httpx.Response(429, headers={"Retry-After": delay})


def success():
    return httpx.Response(200, request=httpx.Request("POST", "https://example.test"),
                          json={"usage": {"prompt_tokens": 1, "completion_tokens": 2},
                                "choices": [{"message": {"content": "{}"}}]})


class GroqCapacityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ai, "_groq_cooldowns", {}))
        self.clock = self.enterContext(patch.object(ai, "time")).monotonic
        self.clock.return_value = 100
        self.post = self.enterContext(patch.object(ai.httpx, "post"))

    def check_limit(self, seconds, key="workspace"):
        with self.assertRaises(ai.AIError) as error:
            ai.groq_json([], key, 128)
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(error.exception.headers, {"Retry-After": str(seconds)})

    def test_scope_and_rounding(self):
        self.post.side_effect = [limited("1.25"), success(), success()]
        self.check_limit(2)
        self.clock.return_value = 101
        self.check_limit(1)
        ai.groq_json([], "another", 128)
        ai.groq_json([], "workspace", 128, model="another-model")
        self.assertEqual(self.post.call_count, 3)
        self.assertNotIn("workspace", repr(ai._groq_cooldowns))

    def test_fallback_and_bound(self):
        with patch.object(ai, "_MAX_COOLDOWNS", 2):
            for key in ("", "invalid", "NaN", "-1"):
                self.post.return_value = limited(key)
                self.check_limit(3, "key" + key)
            self.assertEqual(len(ai._groq_cooldowns), 2)

    def test_one_probe_then_reopen(self):
        started, release = Event(), Event()

        def probe(*args, **kwargs):
            started.set()
            self.assertTrue(release.wait(5))
            return success()

        self.post.return_value = limited("2")
        self.check_limit(2)
        self.clock.return_value = 102
        self.post.side_effect = probe
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(ai.groq_json, [], "workspace", 128)
            try:
                self.assertTrue(started.wait(5))
                self.check_limit(1)
            finally:
                release.set()
            future.result()
        self.assertEqual(self.post.call_count, 2)
        self.assertFalse(ai._groq_cooldowns)

    def test_timeout_releases_probe_and_new_limit_extends_deadline(self):
        self.post.side_effect = [limited("1"), httpx.ReadTimeout("timeout"), limited("5"), success()]
        self.check_limit(1)
        self.clock.return_value = 101
        with self.assertRaises(ai.AIError) as error:
            ai.groq_json([], "workspace", 128)
        self.assertEqual(error.exception.status, 504)
        self.check_limit(5)
        self.clock.return_value = 105
        self.check_limit(1)
        self.clock.return_value = 106
        ai.groq_json([], "workspace", 128)
        self.assertFalse(ai._groq_cooldowns)


class OperationCleanupTests(unittest.TestCase):
    def test_conflict_retries_with_latest_session(self):
        record = {"id": "session", "operation": {"id": "original"}}
        with patch.object(main, "store") as store:
            store.get.side_effect = [record.copy(), dict(record, revision=2)]
            store.save_session.side_effect = [False, True]
            main.clear(record)
            self.assertEqual(store.save_session.call_count, 2)
            store.save_session.assert_called_with({"id": "session", "revision": 2, "operation": None})

    def test_conflict_never_clears_replacement_operation(self):
        record = {"id": "session", "operation": {"id": "original"}}
        replacement = dict(record, operation={"id": "replacement"})
        with patch.object(main, "store") as store:
            store.get.side_effect = [record.copy(), replacement]
            store.save_session.return_value = False
            main.clear(record)
            store.save_session.assert_called_once()
            self.assertEqual(replacement["operation"]["id"], "replacement")

    def test_persistent_conflicts_stop_after_four_attempts(self):
        record = {"id": "session", "operation": {"id": "original"}}
        with patch.object(main, "store") as store:
            store.get.side_effect = [record.copy() for _ in range(4)]
            store.save_session.return_value = False
            main.clear(record)
            self.assertEqual(store.save_session.call_count, 4)
