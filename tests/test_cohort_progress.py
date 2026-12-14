import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from api import store, training


def attempt(tokens, debug=False, **updates):
    record = dict(stage="complete", events=[], ai_model="one",
                  turns=[dict(usage={"input": tokens, "output": 1})],
                  build_results=[dict(passed=True, weight=1)],
                  debug_results=[dict(passed=True, weight=1)] if debug else [])
    return json.dumps({**record, **updates})


class CohortProgressTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        database = patch.multiple(store, SQLITE_PATH=Path(root.name) / "local.sqlite", DATABASE_URL="")
        database.start()
        self.addCleanup(database.stop)
        store.initialize()
        with store.db() as conn:
            conn.execute("INSERT INTO workspaces VALUES ('w','Test')")
            conn.execute("INSERT INTO training_cohorts VALUES ('group','w','Design',1)")
            for member in ("a", "b", "c", "d", "e"):
                conn.execute("INSERT INTO training_members VALUES (?,'group',?,?,'','',NULL)",
                             (member, member, member + "@example.com"))

    def schedule(self, name, start, scores, retest=False, budget=3000):
        frozen = json.dumps({"demo": dict(title="Debug", budget=budget, scoring_version=2, version=1)})
        with store.db() as conn:
            conn.execute("INSERT INTO drives VALUES (?,'w',?,?,?,?)", (name, name, start, start + 100, frozen))
            conn.execute("INSERT INTO training_rounds VALUES (?,'group')", (name,))
            if retest:
                conn.execute("INSERT INTO retests VALUES (?,'baselineb','baseline')", (name,))
            for member in ("b",) if retest else ("a", "b", "c", "d", "e"):
                key = name + member
                if member in scores:
                    conn.execute("INSERT INTO sessions VALUES (?,?,0)", (key, scores[member]))
                conn.execute("INSERT INTO drive_invites VALUES (?,?,'{}','demo',?)",
                             (key, name, key if member in scores else None))
                conn.execute("INSERT INTO training_invites VALUES (?,?)", (key, member))

    def test_paired_measures_exclude_unmatched_learners_and_retests(self):
        self.schedule("baseline", 1, {"a": attempt(100), "b": attempt(800), "d": attempt(500), "e": attempt(300)})
        self.assertIsNone(training.overview("w", "group")["comparison"])
        self.schedule("=latest", 102, {
            "a": attempt(50, True, stage="expired", completion_reason="time_limit"),
            "b": attempt(500, decision={"action": "retest"}),
            "c": attempt(800),
            "d": attempt(50, True, ai_model="two"),
            "e": attempt(200),
        })
        self.schedule("replacement", 300, {"b": attempt(20, True)}, retest=True)
        self.schedule("future", 9_000_000_000, {})
        report = training.overview("w", "group")
        summary = report["comparison"]
        self.assertEqual(summary["latest"]["name"], "=latest")
        self.assertEqual(summary["matched"], 2)
        self.assertEqual(summary["changed_model"], 1)
        self.assertEqual(summary["baseline"]["tokens"], 201)
        self.assertEqual(summary["latest"]["finalized"], 4)
        self.assertEqual(summary["latest"]["invited"], 5)
        self.assertEqual(summary["delta"], {"score": 10, "debug_rate": 50, "tokens": -75})
        self.assertEqual([row["change"] for row in report["learners"]], [20, None, None, None, 0])
        with patch.object(training, "staff_account", return_value={"workspace_id": "w"}):
            response = training.export_progress("group", None)
        workbook = load_workbook(io.BytesIO(response.body))
        self.addCleanup(workbook.close)
        sheet = workbook["Cohort comparison"]
        self.assertEqual(sheet["C2"].data_type, "s")
        self.assertEqual(sheet["D8"].value, -75)
        self.assertEqual(workbook.active.max_row, 17)

    def test_changed_challenge_budget_suppresses_direct_deltas(self):
        self.schedule("baseline", 1, {"a": attempt(20)})
        self.schedule("revision", 110, {"a": attempt(50, True)}, budget=5000)
        result = training.overview("w", "group")
        self.assertIsNone(result["comparison"]["delta"])
        self.assertIn("budget", result["comparison"]["warning"])
        self.assertIsNone(result["learners"][0]["change"])

    def test_no_pairs_and_overlapping_windows(self):
        self.schedule("baseline", 1, {"a": attempt(20)})
        self.schedule("followup", 2, {"b": attempt(50)})
        summary = training.overview("w", "group")["comparison"]
        self.assertIn("overlap", summary["warning"])
        self.assertEqual(summary["matched"], 0)
        self.assertIsNone(summary["baseline"]["score"])
        self.assertIsNone(summary["delta"])

    def test_ineligible_results_cannot_reduce_the_mean(self):
        for updates in (dict(decision={"action": "reject"}), dict(stage="disqualified"),
                        dict(events=[{"incident_kind": "phone_visible"}]),
                        dict(stage="expired", completion_reason="not_started"),
                        dict(operation={"kind": "submit"}), dict(last_submission={"error": "Runner failed"})):
            with self.subTest(updates=updates):
                result = training.round_result(attempt(20, **updates))
                for key in ("score", "tokens", "debug_pass"):
                    self.assertIsNone(result[key])
