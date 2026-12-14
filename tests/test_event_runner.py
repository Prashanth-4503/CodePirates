import os
import unittest

from api import runner
from api.catalog import TEMPLATES
from api.challenge_authoring import verify_challenge


@unittest.skipUnless(os.getenv("PROOFLOOP_WASI_DIR"), "Install the WASI runtime for these checks")
class EventRunnerTests(unittest.TestCase):
    def test_all_reference_solutions_and_mutations(self):
        for challenge in TEMPLATES:
            with self.subTest(task=challenge["title"]):
                self.assertEqual(verify_challenge(challenge)["build_passed"], len(challenge["cases"]))

    def test_javascript_and_python_execution(self):
        for language, source in (("python", "def solve(a,b): return a+b"),
                                 ("javascript", "function solve(a,b){return a+b}")):
            result = runner.evaluate(source, runner.initial_adapter(language),
                                     [{"args": [1, 2], "expected": 3}], language)
            self.assertTrue(result[0]["passed"])

    def test_guest_memory_output_environment_and_compute_isolation(self):
        self.assertTrue(runner.wasi_run("while True: pass", "python")[1])
        self.assertTrue(runner.wasi_run("while (true) {}", "javascript")[1])
        self.assertTrue(runner.wasi_run("print('x'*8000)", "python")[1])
        self.assertTrue(runner.wasi_run("print(open('/etc/hostname').read())", "python")[1])
        out, err = runner.wasi_run("import os; print(len(os.environ))", "python")
        self.assertIsNone(err)
        self.assertEqual(out.strip(), "0")
        for _ in range(4):
            self.assertEqual(runner.wasi_run('console.log(typeof previous); globalThis.previous = 1', 'javascript')[0].strip(), 'undefined')

    def test_clean_python_memory_and_standard_fallback(self):
        from api import wasi_pool
        from unittest.mock import patch

        for _ in range(2 * len(wasi_pool._workers)):
            out, error = runner.wasi_run(
                "import json, builtins, sys\n"
                "print(hasattr(builtins, 'previous'), json.dumps(7), 'pretend' in sys.modules)\n"
                "builtins.previous = True\n"
                "json.dumps = None\n"
                "sys.modules['pretend'] = 1", "python")
            self.assertIsNone(error)
            self.assertEqual(out.strip(), "False 7 False")
        self.assertEqual(wasi_pool.status()["snapshots"], len(wasi_pool._workers))
        ordinary = wasi_pool.Worker()
        self.addCleanup(ordinary.stop)
        with patch.dict(os.environ, PROOFLOOP_WASI_SNAPSHOT="0"):
            for source in ("print('hello 🌱')", "import math;print(math.factorial(10))",
                           "import statistics;print(statistics.mean([1,2,3]))",
                           "import json;print(json.dumps({'x': [None,False]}))"):
                self.assertEqual(runner.wasi_run(source, "python"), ordinary.run(source, "python"))
        self.assertFalse(ordinary.snapshot)
        self.assertTrue(runner.wasi_run("print(1 / 0)", "python")[1])
        self.assertTrue(runner.wasi_run("print(1)\x00", "python")[1])
        self.assertEqual(runner.wasi_run("print(17)", "python")[0].strip(), "17")
