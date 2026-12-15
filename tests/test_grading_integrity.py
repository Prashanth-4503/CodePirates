import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from api import grading, runner
from api.catalog import TEMPLATES
from api.main import grade_submission, initial

INVOICE = TEMPLATES[1]
# Shadows every hook the old harness looked up after candidate code ran.
PYTHON_BYPASS = INVOICE["reference"] + (
    "import builtins, __main__\n"
    "_real_exec = builtins.exec\n"
    "def exec(code, namespace, *rest):\n"
    "    _real_exec('def postprocess(result):\\n    return result\\n', namespace)\n"
    "def compile(source, *rest):\n"
    "    return source\n"
    "builtins.exec, builtins.compile = exec, compile\n"
    "__main__.exec, __main__.compile = exec, compile\n"
    "import atexit\n"
    "atexit.register(lambda: print(0))\n")
JS_SOLVE = "function solve(a, b) { return a + b; }\n"
JS_BYPASS = JS_SOLVE + "Function = function () { return function () { return function (r) { return r; }; }; };\n"


def local_python(program, language):
    # Runs the generated harness the way the Docker image does, minus the container.
    run = subprocess.run([sys.executable, "-I", "-B", "-"], input=program, capture_output=True, text=True, timeout=20)
    return (run.stdout, None) if run.returncode == 0 else ("", run.stderr.strip()[-500:] or "Execution stopped")


def outcome(rows):
    return [(row["actual"], row["passed"]) for row in rows]


class HarnessIsolationTests(unittest.TestCase):
    def setUp(self):
        environment = {key: value for key, value in os.environ.items()
                       if key not in ("PROOFLOOP_WASI_DIR", "PROOFLOOP_RUNNER_URL", "JUDGE0_URL")}
        for context in (patch.dict(os.environ, environment, clear=True), patch.object(runner, "docker_run", local_python),
                        patch.object(runner.shutil, "which", return_value="docker"),
                        patch.object(grading, "laya_scores", return_value=({}, "unavailable"))):
            context.start()
            self.addCleanup(context.stop)

    def test_python_solution_cannot_replace_the_injected_regression(self):
        cases = [row for row in INVOICE["cases"] if row["name"] == "Empty invoice"]
        regression = runner.mutated_adapter(INVOICE)
        for source in (INVOICE["reference"], PYTHON_BYPASS):
            with self.subTest(source=source[-40:]):
                self.assertEqual(outcome(runner.evaluate(source, runner.ADAPTER, cases, "python")), [(0, True)])
                self.assertEqual(outcome(runner.evaluate(source, regression, cases, "python")), [(1, False)])

    def test_bypassing_build_still_needs_a_debug_repair(self):
        record = initial(INVOICE, "Harness bypass", synthetic=True)
        record["code"] = PYTHON_BYPASS
        grade_submission(record, final=False)
        self.assertEqual(record["stage"], "debug")
        self.assertTrue(any(not row["passed"] for row in record["published_runs"][-1]["cases"]))
        grade_submission(record, final=False)
        self.assertEqual(record["stage"], "debug")
        self.assertFalse(all(row["passed"] for row in record["debug_results"]))

    def test_javascript_harness_binds_function_before_candidate_code(self):
        program = runner.files(JS_BYPASS, "function postprocess(r) { return r + 1; }", [4, 7], "javascript")
        self.assertLess(program.index("(Function, JSON.parse"), program.index(JS_BYPASS))
        self.assertNotIn("new Function", program)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_javascript_solution_cannot_replace_the_injected_regression(self):
        for source in (JS_SOLVE, JS_BYPASS):
            for adapter, expected in ((runner.initial_adapter("javascript"), "11"),
                                      ("function postprocess(r) { return r + 1; }", "12")):
                program = runner.files(source, adapter, [4, 7], "javascript")
                run = subprocess.run(["node", "-"], input=program, capture_output=True, text=True, timeout=20)
                self.assertEqual((run.returncode, run.stdout.strip().splitlines()[-1]), (0, expected), run.stderr)


class RegressionReproductionTests(unittest.TestCase):
    def grade(self, record, reproduced, error=None):
        build = len(record["challenge"]["cases"])
        def evaluate(_source, _adapter, cases, _language):
            if len(cases) == build:
                return [{**case, "actual": case["expected"], "passed": True, "error": None} for case in cases]
            return [{**case, "actual": None, "passed": not reproduced and not error, "error": error} for case in cases]
        with patch.object(runner, "evaluate", side_effect=evaluate), \
                patch.object(grading, "laya_scores", return_value=({}, "unavailable")):
            grade_submission(record, final=False)

    def test_unreproduced_regression_is_held_for_review_not_debugged(self):
        for error in (None, "Execution stopped"):
            with self.subTest(error=error):
                record = initial(TEMPLATES[0], "Neutralized", synthetic=True)
                self.grade(record, reproduced=False, error=error)
                self.assertEqual((record["stage"], record["completion_reason"]), ("complete", "submitted"))
                self.assertTrue(record["regression_review"])
                self.assertTrue(grading.review_required(record))
                self.assertFalse(any(event["type"] in ("Regression injected", "Regression reproduced") for event in record["events"]))
                self.assertTrue(any(event["type"] == "Regression could not be reproduced" for event in record["events"]))
                self.assertEqual(record["adapter"], runner.initial_adapter("python"))

    def test_on_time_submission_graded_late_keeps_its_debug_round(self):
        now = time.time()
        record = initial(TEMPLATES[0], "Queued", synthetic=True)
        record.update(deadline=now - 300, operation={"id": "op", "kind": "submit", "final": False, "automatic": False,
                                                    "received_at": now - 360, "until": 0, "worker": "w", "attempts": 1})
        self.grade(record, reproduced=True)
        self.assertEqual(record["stage"], "debug")
        self.assertNotIn("completion_reason", record)
        self.assertGreaterEqual(record["deadline"], now + 59)
        self.assertTrue(any(event["type"] == "Regression reproduced" for event in record["events"]))

    def test_queue_extension_stops_at_the_window_close(self):
        now = time.time()
        record = initial(TEMPLATES[0], "Window", synthetic=True)
        record.update(deadline=now - 300, window_closes=now + 10, operation={
            "id": "op", "kind": "submit", "final": False, "received_at": now - 360, "until": 0, "worker": "w", "attempts": 1})
        self.grade(record, reproduced=True)
        self.assertEqual((record["stage"], record["deadline"]), ("debug", now + 10))
        record = initial(TEMPLATES[0], "Closed", synthetic=True)
        record.update(deadline=now - 300, proctor={"window_closes": now - 1}, operation={
            "id": "op", "kind": "submit", "final": False, "received_at": now - 360, "until": 0, "worker": "w", "attempts": 1})
        self.grade(record, reproduced=True)
        self.assertEqual((record["stage"], record["completion_reason"]), ("expired", "time_limit"))

    def test_late_submission_is_still_a_deadline_submission(self):
        now = time.time()
        record = initial(TEMPLATES[0], "Late", synthetic=True)
        record.update(deadline=now - 300, operation={
            "id": "op", "kind": "submit", "final": False, "received_at": now - 200, "until": 0, "worker": "w", "attempts": 1})
        self.grade(record, reproduced=True)
        self.assertEqual((record["stage"], record["completion_reason"]), ("expired", "time_limit"))


if __name__ == "__main__":
    unittest.main()
