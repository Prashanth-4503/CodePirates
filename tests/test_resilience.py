import os
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from api import cache, intelligence as ai, main
from api.recovery import RecoveryGate


class ResilienceTests(unittest.TestCase):
    def test_single_recovery_probe_and_late_responses(self):
        gate = RecoveryGate()
        with patch("api.recovery.time.monotonic", return_value=1) as clock:
            old = gate.enter()
            gate.finish(old, False)
            self.assertIsNone(gate.enter())
            clock.return_value = 3
            with ThreadPoolExecutor(12) as workers:
                tickets = list(workers.map(lambda _: gate.enter(), range(100)))
            self.assertEqual(tickets.count(None), 99)
            gate.finish(old, True)
            self.assertFalse(gate.available())
            gate.finish(next(t for t in tickets if t is not None), False)
            self.assertEqual(gate.remaining(), 4)
            clock.return_value = 7
            gate.finish(gate.enter(), True)
            gate.finish(old, False)
            self.assertTrue(gate.available())

    @patch.dict(os.environ, REDIS_URL="redis://unused")
    def test_stalled_io_bounds(self):
        release = Event()
        with patch.object(cache, "client") as client, patch.object(cache, "_TIMEOUT", .02), \
                patch.object(cache, "_gate", RecoveryGate(delay=0)):
            client.return_value.ping.side_effect = lambda: release.wait(5)
            try:
                for _ in range(15):
                    self.assertEqual(cache.status(), "bypassed")
                self.assertEqual(client.return_value.ping.call_count, 12)
            finally:
                release.set()
            for _ in range(100):
                if cache.status() == "ready":
                    break
                time.sleep(.01)
            self.assertEqual(cache.status(), "ready")

    @patch.dict(os.environ, REDIS_URL="redis://unused")
    def test_restored_entries_expire_and_cannot_be_swapped(self):
        with patch.object(cache, "client") as client, patch.object(cache, "_gate", RecoveryGate()):
            cache.exchange("reports", [1], {"a": 1}, 9999)
            _, blob, ttl = client.return_value.set.call_args.args
            self.assertEqual(ttl, 60)
            client.return_value.get.return_value = blob
            self.assertIsNone(cache.exchange("reports", [2]))
            self.assertEqual(cache.exchange("reports", [1]), {"a": 1})
            with patch("cryptography.fernet.time.time", return_value=time.time() + 70):
                self.assertIsNone(cache.exchange("reports", [1]))
            self.assertTrue(cache.enabled())

    def test_bad_evidence_rejected(self):
        questions = {"focus": {"criteria": {"0": "no", "1": "yes"}}}
        for probs in ({"0": float("nan"), "1": 1}, {"0": .1, "1": .2},
                      {"0": .9, "1": .1}, {"1": 1}, {"0": False, "1": True}):
            with self.assertRaises(ValueError):
                ai._check_reply({"focus": {"choice": "1", "probabilities": probs}}, questions)

    def test_wedged_worker_is_reaped_and_restarts_are_limited(self):
        spawn = subprocess.Popen
        with patch.object(ai, "_laya_process", None), patch.object(ai, "_laya_ready", False), \
                patch.object(ai, "_laya_gate", RecoveryGate()), patch.object(ai.subprocess, "Popen") as start:
            start.side_effect = lambda cmd, **kwargs: spawn(
                [sys.executable, "-c", "import time; time.sleep(10)"], **kwargs)
            with self.assertRaises(ValueError):
                ai.laya_predict("example", {}, timeout=.1)
            self.assertIsNone(ai._laya_process)
            self.assertEqual(ai.laya_status(), "recovering")
            with self.assertRaises(TimeoutError):
                ai.laya_predict("example", {})
            start.assert_called_once()

    def test_failed_advisory_worker_leaves_published_grade_intact(self):
        for attempts in (0, 3):
            grade = {"id": "focus", "points": 7, "source": "Rule-based"}
            record = {"id": "test", "events": [], "graded_rubric": [grade.copy()],
                      "rubric_job": {"until": 0, "attempts": attempts}}
            with patch.object(main.store, "save_session", return_value=True), \
                    patch.object(main.store, "get", return_value=record), \
                    patch.object(main.grading, "rubric_score", side_effect=RuntimeError) as score:
                for _ in range(3):
                    record["rubric_job"]["until"] = 0
                    main.corroborate(record)
                    if "rubric_job" not in record:
                        break
                self.assertEqual(score.call_count, 3 - attempts)
                self.assertNotIn("rubric_job", record)
                self.assertEqual(record["graded_rubric"], [grade])
                self.assertEqual(record["laya_status"], "unavailable")
