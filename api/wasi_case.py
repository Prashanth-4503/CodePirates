"""One isolated WASI instance per test. Only trusted runtime modules are compiled."""
import json
import os
import sys
import resource
from tempfile import TemporaryDirectory
from pathlib import Path

import wasmtime as wasm


ROOT = Path(os.environ["PROOFLOOP_WASI_DIR"])
CONFIG = wasm.Config()
CONFIG.consume_fuel = True
CONFIG.cache = True
ENGINE = wasm.Engine(CONFIG)
LINKER = wasm.Linker(ENGINE)
LINKER.define_wasi()
MODULES = {lang: wasm.Module.from_file(ENGINE, str(ROOT / path))
           for lang, path in (("python", "python.wasm"), ("javascript", "qjs.wasm"))}


def execute(language, program, *, warm=False):
    with TemporaryDirectory() as tmp, wasm.Store(ENGINE) as store:
        stdout, stderr = Path(tmp) / "out", Path(tmp) / "err"
        store.set_limits(memory_size=128 << 20, instances=1)
        store.set_fuel(8_000_000_000 if warm else 2_000_000_000)
        config = wasm.WasiConfig()
        if language == "python":
            config.argv = ["/python", "-I", "-S", *([] if warm else ["-B"]), "-c", program]
            # The installer alone may generate bytecode, using only a static import list.
            config.preopen_dir(str(ROOT / "lib"), "/usr/local/lib", fs_mutable=warm)
        else:
            config.argv = ["qjs", "-e", program]
        config.stdout_file = str(stdout)
        config.stderr_file = str(stderr)
        store.set_wasi(config)
        start = LINKER.instantiate(store, MODULES[language]).exports(store)["_start"]
        limit = resource.getrlimit(resource.RLIMIT_FSIZE)
        try:
            if not warm:
                resource.setrlimit(resource.RLIMIT_FSIZE, (8192, limit[1]))
            start(store)
        except wasm.ExitTrap as exc:
            if exc.code:
                return "", stderr.read_bytes().decode(errors="replace").strip()[-500:] or "Execution stopped"
        except wasm.Trap:
            return "", "Execution limit exceeded"
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limit)
        if stdout.stat().st_size > 4096 or stderr.stat().st_size > 4096:
            return "", "Output limit exceeded"
        return stdout.read_bytes().decode(errors="replace"), None


if __name__ == "__main__":
    if "--warm" in sys.argv:
        for lang, code in [
            ("python", "import json, math, collections, itertools, re, functools, heapq, bisect, typing; print(42)"),
            ("javascript", "console.log(42)")]:
            result, error = execute(lang, code, warm=True)
            if error or result.strip() != "42":
                raise RuntimeError(error or "Runtime self-check failed")
    else:
        print("ready", flush=True)
        for line in sys.stdin:
            print(json.dumps(execute(*json.loads(line))), flush=True)
