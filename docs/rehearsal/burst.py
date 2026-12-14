import asyncio
import io
import math
import os
import statistics
import sys
import time
import uuid
from collections import Counter

import httpx
import redis
from openpyxl import load_workbook
from proctor_fixture import checks
from test_placement import iso, xlsx

from api import store
from api.provision_admin import issue_admin_invitation

assert "host=/tmp/pl-rehearsal-" in store.DATABASE_URL
N = int(sys.argv[1])
base = "http://localhost/v1"
uid = lambda: str(uuid.uuid4())


def client():
    return httpx.AsyncClient(
        base_url=base,
        transport=httpx.AsyncHTTPTransport(uds=os.environ["API_SOCKET"]),
        timeout=90,
        trust_env=False,
    )


async def main():
    admin = client()
    email = uid() + "@example.test"
    token, _ws, _ = issue_admin_invitation(email, workspace="Offline audit")
    owner = await admin.post(
        "/account/signup",
        json={
            "email": email,
            "password": uid(),
            "name": "Organizer",
            "invitation": token,
        },
    )
    assert owner.status_code == 201, owner.text[:150]
    start = int(time.time()) + 5
    res = await admin.post(
        "/drives",
        data={
            "name": f"{N} seat rehearsal",
            "opens": iso(start),
            "closes": iso(start + 3600),
            "challenge_ids": "retry-scheduler",
        },
        files={
            "file": xlsx(
                [
                    (f"Learner {i}", f"{i}@example.test", "Audit", str(i))
                    for i in range(N)
                ]
            )
        },
    )
    assert res.status_code == 201, res.text[:100]
    drive = res.json()["id"]
    roster = (await admin.get("/drives/" + drive)).json()["roster"]
    assert len({row["code"] for row in roster}) == N
    clients = [client() for _ in roster]
    data = [{"code": r["code"]} for r in roster]
    browser = [
        dict(
            client=uid(),
            consent=True,
            camera=True,
            fullscreen=True,
            visible=True,
            lighting_ok=True,
            **checks(),
        )
        for _ in roster
    ]
    path = [""] * N

    async def burst(name, op):
        async def one(i):
            t = time.perf_counter()
            try:
                r = await op(i)
            except httpx.HTTPError as e:
                return str(type(e)), time.perf_counter() - t, None
            return r.status_code, time.perf_counter() - t, r

        results = await asyncio.gather(*(one(i) for i in range(N)))
        durations = sorted(t for _, t, _ in results)
        print(
            name,
            dict(Counter(s for s, t, r in results)),
            *[
                round(n * 1000)
                for n in (
                    statistics.median(durations),
                    durations[math.ceil(0.95 * N) - 1],
                    max(durations),
                )
            ],
        )
        for status, _, response in results:
            assert response is not None, status
            response.raise_for_status()
        return [r.json() for _, _, r in results]

    early = await clients[0].post("/check-in/begin", json=data[0])
    assert early.status_code == 200 and early.json()["session"]["stage"] == "setup"
    assert not early.json()["session"]["challenge"]["cases"]
    await asyncio.sleep(max(0, start - time.time() + 0.05))
    await burst("check-in", lambda i: clients[i].post("/check-in", json=data[i]))
    begin = await burst(
        "begin", lambda i: clients[i].post("/check-in/begin", json=data[i])
    )
    assert len({r["session"]["id"] for r in begin}) == N
    for i, c in enumerate(clients):
        path[i] = "/sessions/" + begin[i]["session"]["id"]
        c.headers["X-Session-Key"] = begin[i]["access"]
        assert begin[i]["session"]["candidate"] == roster[i]["name"]
    print("drive", drive, "unique", N)
    resumed = await burst(
        "resume", lambda i: clients[i].post("/check-in/begin", json=data[i])
    )
    assert all(a["session"]["id"] == b["session"]["id"] for a, b in zip(begin, resumed))
    ready = await burst(
        "setup", lambda i: clients[i].post(path[i] + "/proctor/ready", json=browser[i])
    )
    for i, c in enumerate(clients):
        session = ready[i]["session"]
        assert (
            session["stage"] == "build"
            and session["deadline"] - session["started"] == 1200
        )
        c.headers["X-ProofLoop-Proctor"] = ready[i]["pass"]
        del browser[i]["room"], browser[i]["desk"]

    async def pulse():
        a = await burst(
            "heartbeat",
            lambda i: clients[i].post(path[i] + "/proctor/heartbeat", json=browser[i]),
        )
        for i, r in enumerate(a):
            if "pass" in r:
                clients[i].headers["X-ProofLoop-Proctor"] = r["pass"]

    await pulse()
    await burst("snapshot", lambda i: clients[i].get(path[i]))

    async def review():
        begin = time.perf_counter()
        rr = await admin.get("/evaluation", params={"drive_id": drive})
        rows = rr.json()
        print(
            "staff",
            rr.status_code,
            len(rows),
            round((time.perf_counter() - begin) * 1000),
            len(rr.content),
            Counter(
                (r["stage"], r["finalizing"], bool(r["evaluation_error"])) for r in rows
            ),
        )
        assert len(rows) == N and not any(r.get("review_required") for r in rows)
        return rows

    await review()
    await pulse()

    async def prompt(stage):
        text = (
            "Use Python standard library only. Given integer timestamps return max(0, retry_at - now), except when attempts_remaining is 0 return None. Verify overdue retries return 0."
            if stage == "build"
            else "Repair the postprocess adapter because due now returns None instead of zero. Return the result unchanged, preserve None for exhausted attempts."
        )
        retries = Counter()

        async def send(i):
            if stage == "debug" and i % 10 == 0:
                extra = " (negative control)"
            else:
                extra = ""
            data = {
                "evidence_id": "case-2" if stage == "debug" else None,
                "prompt": text + extra + f" Check {i} as a timestamp.",
                "request_id": uid(),
            }
            for _ in range(6):
                r = await clients[i].post(path[i] + "/prompt", json=data)
                if r.status_code != 429:
                    break
                retries[429] += 1
                await asyncio.sleep(float(r.headers["retry-after"]) + i % 20 / 10)
            if r.is_success:
                replay = await clients[i].post(path[i] + "/prompt", json=data)
                assert (
                    replay.json()["used"]
                    == r.json()["used"]
                    == (600 if stage == "build" else 1200)
                )
            return r

        turns = await burst("prompt-" + stage, send)
        print("retries", retries)
        return await burst(
            "apply-" + stage,
            lambda i: clients[i].post(
                path[i] + "/apply/" + turns[i]["turns"][-1]["id"]
            ),
        )

    async def submit(stage, rows):
        args = [
            {
                "request_id": uid(),
                "stage": stage,
                "revision_id": row["revisions"][-1]["id"],
            }
            for row in rows
        ]
        started = time.perf_counter()
        await burst(
            "submit-" + stage,
            lambda i: clients[i].post(
                path[i] + "/submit", params={"final": stage == "debug"}, json=args[i]
            ),
        )
        await burst(
            "repeat-submit-" + stage,
            lambda i: clients[i].post(
                path[i] + "/submit", params={"final": stage == "debug"}, json=args[i]
            ),
        )
        last = started
        for _ in range(240):
            await asyncio.sleep(3)
            if stage == "build" and time.perf_counter() - last > 8:
                await pulse()
                last = time.perf_counter()
            results = await review()
            if not any(r["finalizing"] for r in results):
                break
        print("grade elapsed", stage, round(time.perf_counter() - started, 2))
        assert all(
            r["stage"] == ("debug" if stage == "build" else "complete") for r in results
        )

    rows = await prompt("build")
    await pulse()
    retries = Counter()

    async def public(i):
        payload = {"request_id": uid(), "stage": "build", "revision_id": rows[i]["revisions"][-1]["id"]}
        for _ in range(5):
            res = await clients[i].post(path[i] + "/run", json=payload)
            if res.status_code != 503:
                break
            retries[503] += 1
            await asyncio.sleep(float(res.headers.get("retry-after", 3)) + i % 20 / 10)
        return res

    pending = asyncio.create_task(burst("public", public))
    while not pending.done():
        if not (await asyncio.wait([pending], timeout=8))[0]:
            await pulse()
    checked = await pending
    print("public retries", retries)
    assert all(
        item["published_runs"][-1]["counts"] == {"passed": 4, "total": 4}
        for item in checked
    )
    await pulse()
    await submit("build", rows)
    await pulse()
    rows = await prompt("debug")
    await submit("debug", rows)
    snapshots = await burst("final-read", lambda i: clients[i].get(path[i]))
    for i, item in enumerate(snapshots):
        assert item["id"] == begin[i]["session"]["id"] and item["stage"] == "complete"
        assert (
            item["submission"]["state"] == "done"
            and len(item["turns"]) == 2
            and item["used"] == 1200
        )
        assert item["build_counts"] == {"passed": 8, "total": 8}
        assert item["debug_counts"] == {"passed": 8 if i % 10 else 5, "total": 8}, item[
            "debug_counts"
        ]
        assert item["score"]["total"] == (100 if i % 10 else 92.5), item["score"]
    x = await admin.get("/evaluation/export.xlsx", params={"drive_id": drive})
    book = load_workbook(io.BytesIO(x.content))
    print("export", x.status_code, [(sheet.title, sheet.max_row) for sheet in book])
    for _ in range(4):
        completed = await review()
        assert all(r["score"]["version"] == 3 for r in completed)
    assert book["Token analytics"].max_row == 2 * N + 1
    assert book["Rubric evidence"].max_row == 6 * N + 1
    assert book.active.max_row == N + 1
    headers = list(next(book.active.values))
    assert all(
        row[headers.index("Confirmed score /100")] == row[7]
        for row in list(book.active.values)[1:]
    )
    assert {r[headers.index("Attempt ID")] for r in list(book.active.values)[1:]} == {
        item["id"] for item in snapshots
    }
    scores = {item["id"]: item["score"]["total"] for item in snapshots}
    assert {r["id"]: r["score"]["total"] for r in completed} == scores
    assert {
        r[headers.index("Attempt ID")]: r[7] for r in list(book.active.values)[1:]
    } == scores
    print("scores", Counter(scores.values()))
    info = redis.Redis.from_url(os.environ["REDIS_URL"]).info()
    print(
        "cache", info["redis_version"], info["keyspace_hits"], info["keyspace_misses"]
    )
    assert info["keyspace_hits"] > 0
    for c in clients + [admin]:
        await c.aclose()


asyncio.run(main())
