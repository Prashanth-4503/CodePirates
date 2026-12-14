"""Process supervision for WASI cases. No application credentials enter workers."""
import atexit
import json
import os
import queue
import subprocess
import sys
from threading import Timer

from .capacity import setting


class Worker:
    process = None
    snapshot = False
    ready = False

    def stop(self):
        self.ready = False
        child, self.process = self.process, None
        if child:
            child.kill()
            child.wait()
            child.stdin.close()
            child.stdout.close()

    def exchange(self, data, timeout):
        child = self.process
        watchdog = Timer(timeout, child.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            if data:
                child.stdin.write(data + "\n")
                child.stdin.flush()
            response = child.stdout.readline()
            if not response:
                raise OSError("WASI worker stopped")
            return response.strip()
        finally:
            watchdog.cancel()
            watchdog.join()

    def run(self, program, language):
        try:
            if self.process is None or self.process.poll() is not None:
                self.stop()
                root = os.environ["PROOFLOOP_WASI_DIR"]
                entry = "wasi_case.py" if os.getenv("PROOFLOOP_WASI_SNAPSHOT") == "0" else "wasi_snapshot.py"
                self.process = subprocess.Popen(
                    [sys.executable, "-I", os.path.join(os.path.dirname(__file__), entry)],
                    env={"PROOFLOOP_WASI_DIR": root, "XDG_CACHE_HOME": os.path.join(root, "cache"),
                         "RAYON_NUM_THREADS": "1"},
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                mode = self.exchange(None, 55)
                self.snapshot = mode == "snapshot"
                if mode not in ("ready", "snapshot"):
                    raise OSError("WASI initialization failed")
                self.ready = True
            return json.loads(self.exchange(json.dumps([language, program]), 6))
        except Exception:
            self.stop()
            raise


_workers = [Worker() for _ in range(setting("PROOFLOOP_WASI_WORKERS", 2, 4))]
_available = queue.Queue()
for worker in _workers:
    atexit.register(worker.stop)
    _available.put(worker)


def run(program, language):
    worker = _available.get()
    try:
        return worker.run(program, language)
    finally:
        _available.put(worker)


def status():
    ready = [w for w in _workers if w.ready and (child := w.process) and child.poll() is None]
    return {"ready": len(ready), "snapshots": sum(w.snapshot for w in ready), "total": len(_workers)}


def prewarm():
    # Reserve one at a time. If the cold compiler is needed, avoid compiling
    # identical modules in parallel on every core. Never delay API readiness.
    def prepare():
        for _ in _workers:
            if status()["ready"] == len(_workers):
                break
            try:
                run("print(1)", "python")
            except Exception:
                # Real requests will start a fresh supervised worker on demand.
                break
    from threading import Thread
    Thread(target=prepare, name="wasi-prewarm", daemon=True).start()
