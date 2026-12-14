import os
import unittest
from unittest.mock import patch

from api import cache, grading, intelligence, laya_checks, rubric, runner
from api.catalog import TEMPLATES


class ScoringChecks(unittest.TestCase):
    def test_anchor_levels(self):
        for text, levels in (
            ("function input return must use python example empty expected test zero", (0, 0, 0, 0)),
            ("Please help.", (0, 0, 0, 0)),
            ("Return None.", (1, 0, 0, 0)),
            ("Return the delay.", (1, 0, 0, 0)),
            ("Verify the result.", (0, 0, 0, 1)),
            ("Use constant space. Do not test.", (0, 2, 0, 0)),
            ("Given timestamps return the delay. Test negative delays.", (2, 0, 1, 2)),
            ("Given prices return the total. Use linear time. Verify empty input returns zero.", (2, 2, 2, 2)),
        ):
            with self.subTest(text=text):
                self.assertEqual(tuple(rubric.build_levels(text).values()), levels)

    def test_evidence_matches_revision_and_values(self):
        case = dict(name="Due now", expected=0, actual=None, run_id="a", revision_id="b")
        repair = dict(prompt="The Due now test failed. Actual None instead of expected 0. Change only the adapter and preserve exhausted retries.",
                      evidence=[case], revision_id="b", stage="debug")
        self.assertEqual(rubric.improvement_levels(repair), dict(evidence=2, focus=2))
        for changed in (dict(revision_id="c"), dict(evidence=[]),
                        dict(prompt="Due now failed. Actual 0 instead of expected None."),
                        dict(prompt="Due now failed. Actual 50 instead of expected 90.")):
            self.assertLess(rubric.improvement_levels({**repair, **changed})["evidence"], 2)
        initial = dict(prompt="Return a delay and verify the result.")
        self.assertEqual(rubric.select([initial, {**initial, "stage": "debug"}])[1], {})
        self.assertEqual(rubric.select([initial, repair, dict(prompt="fix it")])[1], repair)

    def test_both_score_extremes_and_partial_weight(self):
        record = {"scoring_version": 2, "challenge": TEMPLATES[0], "turns": []}
        self.assertEqual(grading.score(record)["total"], 0)
        record["turns"] = [dict(prompt="Given timestamps return the delay. Use constant time. Test zero attempts returns None."),
                           dict(stage="debug", prompt="Actual None instead of expected 0. Change only the adapter and preserve None.",
                                revision_id="b", evidence=[dict(name="Due", expected=0, actual=None, run_id="a", revision_id="b")])]
        record["graded_rubric"], _ = grading.rubric_score(record, False)
        record["build_results"] = record["debug_results"] = [dict(passed=True, weight=3)]
        self.assertEqual(grading.score(record)["total"], 100)
        record["build_results"] = [dict(passed=True, weight=3), dict(passed=False, weight=1)]
        self.assertEqual(grading.score(record)["total"], 92.5)
        self.assertFalse(runner.exact({"amounts": [False]}, {"amounts": [0]}))
        self.assertTrue(runner.exact({"a": 1, "b": [2]}, {"b": [2], "a": 1}))

    def test_checks_are_advisory_and_phase_scoped(self):
        record = dict(scoring_version=2, challenge=TEMPLATES[0],
                      turns=[dict(prompt="Return the total."), dict(prompt="Replace the aggregation.", stage="debug")])
        def score():
            return grading.rubric_score(record)[0]
        baseline, _ = grading.rubric_score(record, False)
        answer = dict(choice="present", probabilities={"present": .95, "absent": .05})
        for change in (dict(abstain=True), dict(unbound=True), dict(route="review")):
            self.assertTrue(laya_checks.interpret({**answer, **change})["review"])
        self.assertIsNone(laya_checks.interpret(dict(choice="present", probabilities={"present":float("nan"),"absent":0})))
        with patch.object(intelligence, "laya_predict", side_effect=lambda text, qs: {k:answer for k in qs}) as model:
            rows = score()
            self.assertEqual(rows[0]["model_check"], "supported")
            self.assertEqual([call.args[0] for call in model.call_args_list], [t["prompt"] for t in record["turns"]])
        with patch.object(intelligence, "laya_predict", side_effect=TimeoutError):
            fallback = score()
        for result in (rows, fallback):
            self.assertEqual([r["points"] for r in result], [r["points"] for r in baseline])

    def test_cache_fails_open_and_isolates_workspaces(self):
        class Memory:
            data = {}
            def set(self, key, value, ex):
                self.data[key] = value
            def get(self, key):
                return self.data.get(key)
        storage = Memory()
        with patch.dict(os.environ, REDIS_URL="redis://unused"), patch.object(cache, "_gate", cache.RecoveryGate()), patch.object(cache, "client", return_value=storage):
            cache.exchange("reports", ["a", 1], ["private"], ttl=60)
            self.assertNotIn("private", str(storage.data))
            self.assertIsNone(cache.exchange("reports", ["b", 1]))
            self.assertIsNone(cache.exchange("reports", ["a", 2]))
            self.assertEqual(cache.exchange("reports", ["a", 1]), ["private"])
            storage.data[next(iter(storage.data))] = b"corrupt"
            self.assertIsNone(cache.exchange("reports", ["a", 1]))
            self.assertTrue(cache.enabled())
            cache.exchange("reports", ["a", 1], ["repaired"], ttl=60)
            self.assertEqual(cache.exchange("reports", ["a", 1]), ["repaired"])
