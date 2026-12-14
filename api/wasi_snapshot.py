"""Take a clean interpreter image before CPython teardown. Only the pinned runtime is eligible."""
import hashlib

# Function and global indices belong exclusively to the CPython 3.15.2 WASI
# binary installed by install-wasi.sh. Never transform guest code or other builds.
DIGEST = "dd076791fb6d1286a5dfe105852dfb3367e10562de68ca0a618e615625cdf636"


def instrument(runtime):
    if hashlib.sha256(runtime).hexdigest() != DIGEST:
        raise ValueError("Unknown Python WASI build")
    exports = b"\x02\x06memory\x02\x00\x06_start\x00+"
    # Add host-only exports for the stack pointer, malloc, PyRun_SimpleStringFlags
    # and Py_FinalizeEx. All sizes here fit a single unsigned LEB128 byte.
    extra = (b"\x02sp\x03\x00" b"\x05alloc\x00\xb7\x53"
             b"\x03run\x00\xda\x27" b"\x06finish\x00\xcb\x26")
    section = bytes([7, len(exports)]) + exports
    replacement = bytes([7, len(exports) + len(extra), 6]) + exports[1:] + extra
    # The sole call to Py_FinalizeEx in Py_RunMain becomes a breakpoint.
    finish = b"\x10\xcb\xa6\x80\x80\x00"
    if runtime.count(section) != 1 or runtime.count(finish) != 1:
        raise ValueError("Unrecognized Python bootstrap")
    return runtime.replace(section, replacement).replace(finish, b"\x00" + b"\x01" * 5)


def prepare(runtime):
    """Snapshot only initialized guest pages. No host handles or candidate data."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import wasmtime as wasm

    root = runtime["ROOT"]
    engine = runtime["ENGINE"]
    linker = runtime["LINKER"]
    module = wasm.Module(engine, instrument((root / "python.wasm").read_bytes()))
    with TemporaryDirectory() as tmp, wasm.Store(engine) as store:
        config = wasm.WasiConfig()
        config.argv = ["/python", "-I", "-S", "-B", "-u", "-c", "import json; del json"]
        config.preopen_dir(str(root / "lib"), "/usr/local/lib", fs_mutable=False)
        stderr = Path(tmp) / "boot-error"
        config.stderr_file = str(stderr)
        store.set_limits(memory_size=128 << 20, instances=1)
        store.set_fuel(2_000_000_000)
        store.set_wasi(config)
        exports = linker.instantiate(store, module).exports(store)
        memory = exports["memory"]
        pristine = memory.read(store)
        try:
            exports["_start"](store)
        except wasm.Trap as trap:
            if (trap.trap_code != wasm.TrapCode.UNREACHABLE or not trap.frames
                    or trap.frames[0].func_name != "Py_RunMain" or stderr.stat().st_size):
                raise
        else:
            raise RuntimeError("Missing snapshot breakpoint")
        initialized = memory.read(store)
        pristine.extend(bytes(len(initialized) - len(pristine)))
        pages = []
        for start in range(0, len(initialized), 4096):
            piece = initialized[start:start + 4096]
            if piece == pristine[start:start + 4096]:
                continue
            if not pages or pages[-1][0] + len(pages[-1][1]) != start:
                pages.append((start, bytearray()))
            pages[-1][1].extend(piece)
        size = memory.size(store)
        pointer = exports["sp"].value(store)
        fuel = store.get_fuel()

    def execute(program):
        import resource
        if "\0" in program:
            return "", "Source contains a null byte"
        with TemporaryDirectory() as tmp, wasm.Store(engine) as store:
            stdout, stderr = Path(tmp) / "out", Path(tmp) / "err"
            config = wasm.WasiConfig()
            config.argv = ["/python", "-I", "-S", "-B", "-u", "-c", program]
            config.preopen_dir(str(root / "lib"), "/usr/local/lib", fs_mutable=False)
            config.stdout_file = str(stdout)
            config.stderr_file = str(stderr)
            store.set_limits(memory_size=128 << 20, instances=1)
            store.set_fuel(fuel)
            store.set_wasi(config)
            guest = linker.instantiate(store, module).exports(store)
            mem = guest["memory"]
            if size > mem.size(store):
                mem.grow(store, size - mem.size(store))
            for offset, chunk in pages:
                mem.write(store, chunk, offset)
            guest["sp"].set_value(store, pointer)
            source = program.encode() + b"\0"
            limit = resource.getrlimit(resource.RLIMIT_FSIZE)
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (8192, limit[1]))
                address = guest["alloc"](store, len(source))
                if not address:
                    return "", "Source size limit exceeded"
                mem.write(store, source, address)
                # Unbuffered output. Destroy the guest when the harness returns,
                # without running candidate-registered interpreter shutdown hooks.
                error = guest["run"](store, address, 0)
            except wasm.ExitTrap as exc:
                error = exc.code
            except wasm.Trap:
                return "", "Execution limit exceeded"
            finally:
                resource.setrlimit(resource.RLIMIT_FSIZE, limit)
            if stdout.stat().st_size > 4096 or stderr.stat().st_size > 4096:
                return "", "Output limit exceeded"
            if error:
                return "", stderr.read_bytes().decode(errors="replace").strip()[-500:] or "Execution stopped"
            return stdout.read_bytes().decode(errors="replace"), None
    return execute


if __name__ == "__main__":
    import json
    import runpy
    import sys
    from pathlib import Path

    # Workers run with -I and cannot import application modules from the cwd.
    runtime = runpy.run_path(str(Path(__file__).with_name("wasi_case.py")))
    fast = None
    try:
        candidate = prepare(runtime)
        for source, expected in (("import json; print(json.dumps([1, 2])); previous = 1", "[1, 2]"),
                                 ("import os; print(len(os.environ), 'previous' in globals())", "0 False")):
            out, err = candidate(source)
            if err or out.strip() != expected:
                raise RuntimeError("Guest self-test failed")
        fast = candidate
    except Exception as error:
        print("Using standard isolated runner:", type(error).__name__, file=sys.stderr)
    print("snapshot" if fast else "ready", flush=True)
    for line in sys.stdin:
        language, program = json.loads(line)
        result = fast(program) if fast and language == "python" else runtime["execute"](language, program)
        print(json.dumps(result), flush=True)
