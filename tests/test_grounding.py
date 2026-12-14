"""Synthetic rubric regression cases, not a validation of hiring outcomes."""
from copy import deepcopy
import unittest

from api import grading, grounding, intelligence, rubric
from api.catalog import TEMPLATES


def score(challenge, prompt, version=rubric.VERSION, followups=()):
    record = dict(challenge=challenge, scoring_version=version, turns=[dict(stage="build", prompt=prompt), *followups])
    record["graded_rubric"], _ = grading.rubric_score(record, use_laya=False)
    return grading.score(record)


class TaskEvidenceTests(unittest.TestCase):
    def test_original_misranking_and_version_freeze(self):
        unrelated = "Given a list of prices, return the sum. Use Python. For an empty list return 0. Test with [1,2]."
        related = "Calculate seconds until retry. Clamp past deadlines to zero. Exhausted attempts mean None. No imports. Check (10,20,1) gives 0."
        retry = TEMPLATES[0]
        self.assertEqual(score(retry, unrelated, 2)["quality"], 40)
        self.assertEqual(score(retry, unrelated)["quality"], 0)
        self.assertEqual(score(retry, related)["quality"], 40)
        self.assertEqual(score(retry, "Retry Scheduler: " + unrelated)["quality"], 0)
        r = dict(stage="build", turns=[], challenge=retry, scoring_version=3)
        self.assertTrue(intelligence.prompt_guardrail(r, unrelated, []))
        self.assertIsNone(intelligence.prompt_guardrail(r, related, []))

    def test_public_examples_and_conflicts(self):
        for task, args, result, bad in [
            (0, "(100,100,1)", "0", "1"),
            (0, "(90,100,2)", "zero", "None"),
            (0, "(140,100,2)", "40", "0"),
            (1, "[]", "0", "42"),
            (1, "[[250,2]]", "500", "250"),
        ]:
            with self.subTest(args=args):
                prompt = f"Given the inputs return the result. No imports. Test {args} -> "
                good = score(TEMPLATES[task], prompt + result.replace("zero", "0"))
                conflict = score(TEMPLATES[task], prompt + bad)
                self.assertEqual(good["quality"], 40)
                self.assertLess(conflict["quality"], 40)
                self.assertIn("conflicts", conflict["rubric"][2]["reason"])
        self.assertIsNone(grounding.example_status("(100,100,1) -> 00", TEMPLATES[0]))

    def test_public_signals_only_and_custom_tasks(self):
        task = deepcopy(TEMPLATES[0])
        task.update(id="new", title="Parcel sorting", description="Group parcels by destination depot.")
        task["cases"] = [dict(hidden=True, name="Secret", args=[25], expected=17)]
        prompt = "Given parcels, return a mapping by depot. Use Python. Test an empty list returns {}."
        self.assertEqual(score(task, prompt)["quality"], 40)
        self.assertNotIn("secret", grounding.anchors(task))
        self.assertIsNone(grounding.example_status("(25) -> 5", task))
        self.assertEqual(score(TEMPLATES[0], prompt)["quality"], 0)
        self.assertEqual(score(TEMPLATES[2], "Given events, return a mapping of units per account. Use Python. Verify empty input returns {}.")["quality"], 40)

    def test_both_illustrative_reports(self):
        for task, prompt, expected in [
            (0, "Given retry times, return the delay or None if exhausted. No imports. Test (100,100,1) → 0.", 40),
            (1, "Given a list of prices and quantities, return the invoice total in cents. For an empty invoice, return 0. Test the empty list.", 30),
        ]:
            self.assertEqual(score(TEMPLATES[task], prompt)["quality"], expected)

    def test_followup_must_be_grounded(self):
        task = TEMPLATES[0]
        first = "When retries are overdue return zero."
        follow = dict(prompt="The sum was incorrect. Change the invoice prices and preserve the quantities.")
        self.assertEqual(score(task, first, followups=[follow])["improvement"], 0)
        attached = dict(prompt="Actual None instead of expected 0. Change only the adapter and preserve other values.",
                        revision_id="v", stage="debug",
                        evidence=[dict(name="Due now", revision_id="v", run_id="r", expected=0, actual=None)])
        self.assertEqual(score(task, first, followups=[follow, attached])["improvement"], 10)
