import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from api import benchmark_laya as bench, calibration, grading, intelligence
from api.catalog import TEMPLATES


class CalibrationTests(unittest.TestCase):
    def test_independent_split_and_checkpoint(self):
        prompts = set()
        for filename in ("samples", "holdout", "blind"):
            for row in json.loads(Path("tests", "laya_" + filename + ".json").read_text()):
                key = " ".join(row[-2].casefold().split())
                self.assertNotIn(key, prompts)
                prompts.add(key)
        with self.assertRaises(ValueError):
            bench.fit([("blind", 1, "return", "contract", True, {})])

    def test_calibration_keeps_abstention_and_disagreement(self):
        present = dict(choice="present", probabilities={"present": .93, "absent": .07})
        absent = dict(choice="absent", probabilities={"present": .42, "absent": .58})
        for answer in (absent, dict(present, abstain=True), dict(present, route="review"), dict(present, unbound=True)):
            result = calibration.classify(answer, "verification", "Add tests.", calibration.WEIGHTS, calibration.CUTOFF)
            self.assertTrue(result["review"])

    def test_frozen_parameters_and_blind_performance(self):
        saved = json.loads(Path("tests/laya_checkpoint_outputs.json").read_text())
        self.assertEqual(saved["checkpoint"], calibration.REVISION)
        def samples(name):
            prompts = json.loads(Path("tests", "laya_" + name + ".json").read_text())
            for n, row in enumerate(prompts):
                actual = saved[name][n]
                answers = {key: {"choice": "present" if p > .5 else "absent",
                                 "probabilities": {"present": p, "absent": 1 - p}}
                           for key, p in actual.items()}
                yield name, n, row[-2], row[-1], answers
        data = list(bench.rows([*samples("samples"), *samples("holdout")]))
        weights, cutoff, _ = bench.calibrate(data)
        self.assertEqual((tuple(weights), cutoff), (calibration.WEIGHTS, calibration.CUTOFF))
        blind = list(bench.rows(samples("blind")))
        report = bench.evaluate(blind, weights, cutoff)
        self.assertEqual(report["total"], 108)
        self.assertGreaterEqual(report["correct"], 64)
        self.assertLessEqual(report["fp"], 1)
        self.assertLessEqual(report["incorrect"], 7)

    def test_fallback_checkpoint_and_advisory_only(self):
        record = dict(scoring_version=2, challenge=TEMPLATES[0], turns=[dict(prompt="Return the total.")])
        baseline = grading.rubric_score(record, False)[0]
        answer = dict(choice="present", probabilities={"present": .75, "absent": .25})
        with patch.object(intelligence, "laya_predict", return_value={"contract": answer}):
            for checkpoint in ("", "other"):
                with patch.dict(os.environ, LAYA_MODEL=checkpoint):
                    rows, _ = grading.rubric_score(record)
                    self.assertEqual([r["points"] for r in rows], [r["points"] for r in baseline])
                    self.assertEqual(rows[0]["calibration"], None if checkpoint else calibration.PROFILE)
                    self.assertEqual(rows[0]["model_check"], "abstained" if checkpoint else "supported")
