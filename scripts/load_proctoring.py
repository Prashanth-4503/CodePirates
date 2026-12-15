"""Load test for proctored assessments.

Seeds N proctored attempts in the database the API uses, then has every simulated candidate
complete the system check and run the steady-state traffic of a real attempt: a heartbeat
every 10 seconds (with the same jitter as the browser) and an occasional incident with a photo.

    DATABASE_URL=... python -m scripts.load_proctoring --base-url http://127.0.0.1:8765 --candidates 600

Run it against a staging deployment backed by the production database engine. SQLite numbers
only show the API's own overhead, because SQLite serialises every write.
"""
import argparse
import asyncio
import multiprocessing
import os
import random
import statistics
import sys
import time
import uuid
from collections import defaultdict
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from proctor_fixture import checks, photo  # noqa: E402

os.environ.setdefault("PROOFLOOP_PROCTORING", "1")
from api import store  # noqa: E402
from api.catalog import TEMPLATES  # noqa: E402
from api.main import initial  # noqa: E402

latencies = defaultdict(list)
# (monotonic time, ms) per heartbeat, to separate the start burst from steady state.
heartbeat_times = []
failures = defaultdict(lambda: defaultdict(int))


async def call(client, name, method, url, **kwargs):
    started = time.perf_counter()
    try:
        response = await client.request(method, url, **kwargs)
    except httpx.HTTPError as error:
        failures[name][type(error).__name__] += 1
        return None
    elapsed = (time.perf_counter() - started) * 1000
    latencies[name].append(elapsed)
    if name == "heartbeat":
        heartbeat_times.append((time.time(), elapsed))
    if response.status_code >= 400:
        failures[name][response.status_code] += 1
        return None
    return response


async def candidate(client, attempt, until, incident_rate, start_spread):
    # Candidates of a placement drive start within a short window, not all at once.
    await asyncio.sleep(random.uniform(0, start_spread))
    path = "/v1/sessions/" + attempt["id"]
    headers = {"X-Session-Key": attempt["access"]}
    browser = {"client": str(uuid.uuid4()), "consent": True, "camera": True, "fullscreen": True,
               "visible": True, "lighting_ok": True, **checks(), "face_distance": 0.42, "liveness": True,
               "id_name_match": True}
    ready = await call(client, "ready", "POST", path + "/proctor/ready", headers=headers, json=browser)
    if not ready:
        return
    proctor = ready.json()["pass"]
    small = {key: browser[key] for key in ("client", "camera", "fullscreen", "visible", "lighting_ok",
                                           "mic_live", "screen_shared")}
    image = photo(size=(320, 240))
    while time.time() < until:
        await asyncio.sleep(10 + random.uniform(-2, 2))
        beat = await call(client, "heartbeat", "POST", path + "/proctor/heartbeat",
                          headers={**headers, "X-ProofLoop-Proctor": proctor}, json=small)
        if beat:
            proctor = beat.json()["pass"]
        if random.random() < incident_rate:
            incident = {"id": str(uuid.uuid4()), "kind": "phone_visible", "image": image,
                        "observed_at": int(time.time() * 1000), "confidence": 0.7}
            await call(client, "incident", "POST", path + "/proctor/incident",
                       headers={**headers, "X-ProofLoop-Proctor": proctor}, json=incident)


def seed(count):
    store.startup()
    attempts = []
    for index in range(count):
        record = initial(TEMPLATES[0], f"Load candidate {index}")
        store.create_session(record)
        attempts.append({"id": record["id"], "access": record["access"]})
    return attempts


def percentile(values, share):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


async def drive(attempts, args, until):
    limits = httpx.Limits(max_connections=len(attempts), max_keepalive_connections=len(attempts))
    async with httpx.AsyncClient(base_url=args.base_url, timeout=30, limits=limits) as client:
        await asyncio.gather(*(candidate(client, attempt, until, args.incident_rate, args.start_spread)
                               for attempt in attempts))


def worker(job):
    # A single Python process cannot drive hundreds of connections without adding its own
    # delay to every measurement, so candidates are split across processes.
    attempts, args, until = job
    asyncio.run(drive(attempts, args, until))
    return dict(latencies), heartbeat_times, {name: dict(rows) for name, rows in failures.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--candidates", type=int, default=600)
    parser.add_argument("--duration", type=int, default=120, help="Seconds of steady-state traffic")
    parser.add_argument("--start-spread", type=float, default=30, help="Seconds over which candidates start")
    parser.add_argument("--incident-rate", type=float, default=0.03, help="Chance of an incident per heartbeat")
    parser.add_argument("--processes", type=int, default=8, help="Load generator processes")
    args = parser.parse_args()

    attempts = seed(args.candidates)
    print(f"Seeded {len(attempts)} proctored attempts")
    started = time.time()
    until = started + args.start_spread + args.duration
    slices = [attempts[index::args.processes] for index in range(args.processes)]
    with multiprocessing.Pool(args.processes) as pool:
        results = pool.map(worker, [(part, args, until) for part in slices if part])
    elapsed = time.time() - started
    for rows, beats, errors in results:
        for name, values in rows.items():
            latencies[name].extend(values)
        heartbeat_times.extend(beats)
        for name, counts in errors.items():
            for kind, count in counts.items():
                failures[name][kind] += count

    total = sum(len(rows) for rows in latencies.values())
    print(f"\n{args.candidates} candidates, {elapsed:.0f} s, {total} requests, {total / elapsed:.1f} req/s")
    print(f"{'endpoint':<10} {'count':>6} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8} {'max ms':>8}  errors")
    for name in ("ready", "heartbeat", "incident"):
        rows = latencies.get(name, [])
        errors = dict(failures.get(name, {}))
        if not rows:
            print(f"{name:<10} {0:>6}  errors={errors}")
            continue
        print(f"{name:<10} {len(rows):>6} {statistics.median(rows):>8.0f} {percentile(rows, .95):>8.0f} "
              f"{percentile(rows, .99):>8.0f} {max(rows):>8.0f}  {errors or ''}")
    steady_from = started + args.start_spread + 15
    steady = [ms for at, ms in heartbeat_times if at >= steady_from]
    if steady:
        print(f"{'steady':<10} {len(steady):>6} {statistics.median(steady):>8.0f} {percentile(steady, .95):>8.0f} "
              f"{percentile(steady, .99):>8.0f} {max(steady):>8.0f}  heartbeats after every candidate checked in")
    failed = sum(sum(errors.values()) for errors in failures.values())
    if failed:
        print(f"\n{failed} failed requests")
        sys.exit(1)


if __name__ == "__main__":
    main()
