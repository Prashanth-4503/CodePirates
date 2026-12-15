import base64
import concurrent.futures
import json
import os
import shutil
import select
import subprocess
import tempfile
import textwrap
import time
import uuid
from threading import BoundedSemaphore

import httpx

from .capacity import setting

class RunnerError(Exception):
    pass

ADAPTER = "def postprocess(result):\n    return result\n"


RUN_SLOTS = BoundedSemaphore(setting("PROOFLOOP_CASE_SLOTS", 3, 32))

def files(source, adapter, args, language):
    # The harness binds every builtin it calls before candidate code runs, and candidate
    # globals live in their own scope. Otherwise a solution that redefines exec, compile or
    # Function replaces the injected postprocess and passes the debug round unrepaired.
    if language == "javascript":
        args_json = json.dumps(json.dumps(args))
        adapter_fn = json.dumps(adapter + "\nreturn postprocess;")
        return ("const _pl_finish = ((F, parse, stringify, log) => (solve) =>\n"
                f"  log(stringify(F({adapter_fn})()(solve(...parse({args_json}))))))"
                "(Function, JSON.parse, JSON.stringify, console.log.bind(console));\n"
                f"const _pl_solve = (() => {{\n{source}\n;return solve;\n}})();\n_pl_finish(_pl_solve);\n")
    return ("def _pl_main():\n"
            "    run, build, namespace = exec, compile, dict\n"
            "    import json, os\n"
            "    dumps, loads, write, leave = json.dumps, json.loads, os.write, os._exit\n"
            "    solution = namespace(__name__='__main__')\n"
            f"    run(build({source!r}, 'solution.py', 'exec'), solution)\n"
            f"    result = solution['solve'](*loads({json.dumps(args)!r}))\n"
            "    harness = namespace()\n"
            f"    run(build({adapter!r}, 'adapter.py', 'exec'), harness)\n"
            "    write(1, (dumps(harness['postprocess'](result), allow_nan=False) + '\\n').encode())\n"
            # Exit before candidate atexit hooks can print a line after the graded output.
            "    leave(0)\n"
            "_pl_main()\n")

def initial_adapter(language):
    return "function postprocess(result) {\n  return result;\n}\n" if language == "javascript" else ADAPTER

def mutated_adapter(challenge):
    regression = challenge["regression"]
    if challenge["language"] == "javascript":
        return "function postprocess(result) {\n" + textwrap.indent(regression, "  ") + "\n}\n"
    return "def postprocess(result):\n" + textwrap.indent(regression, "    ") + "\n"

def docker_run(program, language):
    image = os.getenv("RUNNER_JS_IMAGE", "node:22-alpine") if language == "javascript" else os.getenv("RUNNER_PY_IMAGE", "python:3.12-alpine")
    argv = ["node", "-"] if language == "javascript" else ["python", "-I", "-B", "-"]
    name = "proofloop-" + uuid.uuid4().hex
    try:
        with tempfile.TemporaryFile() as source:
            source.write(program.encode())
            source.seek(0)
            with subprocess.Popen([
                "docker", "run", "--pull=never", "--rm", "--name", name, "-i",
                "--network", "none", "--user", "65534:65534", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges:true", "--read-only",
                "--memory", "128m", "--memory-swap", "128m", "--pids-limit", "24", "--cpus", "0.5",
                "--ulimit", "cpu=2:2", "--ulimit", "fsize=65536:65536", "--log-driver", "none",
                image, *argv,
            ], stdin=source, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as run:
                deadline = time.monotonic() + 8
                data = bytearray()
                while len(data) < 4097:
                    left = deadline - time.monotonic()
                    if left <= 0 or not select.select([run.stdout], [], [], left)[0]:
                        return stop_container(run, name, "Time limit exceeded")
                    chunk = os.read(run.stdout.fileno(), 4097 - len(data))
                    if not chunk:
                        break
                    data.extend(chunk)
                if len(data) > 4096:
                    return stop_container(run, name, "Output limit exceeded")
                try:
                    run.wait(timeout=max(0.05, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    return stop_container(run, name, "Time limit exceeded")
                out = data.decode(errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        raise RunnerError("Docker runner is unavailable") from exc
    if run.returncode == 125:
        raise RunnerError("Docker runner is unavailable. Check the daemon and runner images.")
    if run.returncode:
        return "", out.strip()[-500:] or "Execution stopped"
    return out, None

def stop_container(process, name, message):
    process.kill()
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5, check=False)
    return "", message

def judge_run(program, language):
    url = os.environ["JUDGE0_URL"].rstrip("/")
    headers = {"X-Auth-Token": os.environ["JUDGE0_TOKEN"]} if os.getenv("JUDGE0_TOKEN") else {}
    language_id = int(os.getenv("JUDGE0_JS_ID", "63") if language == "javascript" else os.getenv("JUDGE0_PY_ID", "71"))
    try:
        with httpx.Client(timeout=15) as client:
            response = client.post(url + "/submissions", params={"base64_encoded": "true", "wait": "true"}, headers=headers,
                                   json={"source_code": base64.b64encode(program.encode()).decode(), "language_id": language_id,
                                         "cpu_time_limit": 2, "wall_time_limit": 5, "memory_limit": 128000,
                                         "max_file_size": 64, "enable_network": False})
            response.raise_for_status()
            result = response.json()
        status = result["status"]
        if status["id"] in (1, 2, 13):
            raise RunnerError("Judge0 could not complete execution")
        def decoded(field):
            return base64.b64decode(result.get(field) or "").decode(errors="replace")[:4097]
        return (decoded("stdout"), None) if status["id"] == 3 else ("", decoded("stderr")[-500:] or status["description"])
    except (ValueError, KeyError, httpx.HTTPError) as exc:
        raise RunnerError("Judge0 rejected the run or is unavailable") from exc

def sandbox_run(program, language):
    try:
        response = httpx.post(
            os.environ["PROOFLOOP_RUNNER_URL"],
            headers={"X-ProofLoop-Proxy": os.environ["PROOFLOOP_PROXY_TOKEN"]},
            json={"program": program, "language": language},
            timeout=45,
        )
        response.raise_for_status()
        result = response.json()
        return result["output"], result["error"]
    except (ValueError, KeyError, httpx.HTTPError) as error:
        raise RunnerError("Hosted runner is temporarily unavailable") from error

def wasi_run(program, language):
    from . import wasi_pool
    try:
        return wasi_pool.run(program, language)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise RunnerError("The isolated grader restarted. Retry this revision.") from error


def warm_status():
    if not os.getenv("PROOFLOOP_WASI_DIR"):
        return None
    from . import wasi_pool
    return wasi_pool.status()


def backend():
    if os.getenv("PROOFLOOP_WASI_DIR"):
        return "WASI"
    if os.getenv("PROOFLOOP_RUNNER_URL"):
        return "Vercel Sandbox"
    return "Judge0" if os.getenv("JUDGE0_URL") else "Docker"


def exact(actual, expected):
    # Python considers [False] equal to [0]. Compare nested JSON types too.
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(exact(a, e) for a, e in zip(actual, expected))
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(exact(actual[k], v) for k, v in expected.items())
    return actual == expected


def evaluate(code, adapter, cases, language):
    if os.getenv("PROOFLOOP_WASI_DIR"):
        execution = wasi_run
    elif os.getenv("PROOFLOOP_RUNNER_URL"):
        execution = sandbox_run
    elif os.getenv("JUDGE0_URL"):
        execution = judge_run
    else:
        execution = docker_run
    if execution is docker_run and not shutil.which("docker"):
        raise RunnerError("No isolated runner is configured. Set JUDGE0_URL or install Docker.")
    def run(case):
        with RUN_SLOTS:
            output, error = execution(files(code, adapter, case["args"], language), language)
        if len(output) > 4096:
            output, error = "", "Output limit exceeded"
        actual = None
        if not error:
            try:
                actual = json.loads(output.strip().splitlines()[-1])
            except (IndexError, ValueError):
                error = "The function did not return a JSON-compatible value"
        passed = not error and exact(actual, case["expected"])
        return {**case, "actual": actual, "passed": bool(passed), "error": error}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(run, cases))
