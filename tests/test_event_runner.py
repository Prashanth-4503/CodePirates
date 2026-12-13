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
