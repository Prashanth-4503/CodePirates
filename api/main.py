import asyncio
import base64
import contextlib
import copy
import hmac
import logging
import os
import secrets
import time
import uuid
from threading import Event, Thread
from typing import Annotated, Literal

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from . import live_frames, pilots, rubric as scoring_rules, cache, provider_settings, accounts, capacity, circuit_coach, drives, google_login, grading, intelligence, notifications, operations, proctoring, races, runner, store, training
from .race_updates import RaceUpdates
from .challenge_authoring import Challenge, ChallengeBrief, generate_challenge, prepare_challenge, verify_challenge

logger = logging.getLogger(__name__)
SUBMISSION_LEASE = 30
SUBMISSION_MAX_TRIES = 3

def identifier():
    return uuid.uuid4().hex

def event(record, label, **data):
    record["events"].append({"type": label, "at": time.time(), **data})

def revision(record, source):
    item = {"id": identifier(), "code": record["code"], "adapter": record["adapter"], "source": source, "at": time.time()}
    record["revisions"].append(item)
    return item["id"]

def initial(challenge, candidate, synthetic=False, *, practice=False):
    now = time.time()
    record = {"id": identifier(), "access": secrets.token_urlsafe(32), "candidate": candidate,
              "challenge": copy.deepcopy(challenge), "started": now, "deadline": now + challenge["minutes"] * 60,
              "practice": practice, "scoring_version": scoring_rules.VERSION, "stage": "build", "synthetic": synthetic, "code": challenge["starter"],
              "adapter": runner.initial_adapter(challenge["language"]), "events": [], "turns": [], "revisions": [],
              "published_runs": [], "build_results": [], "debug_results": [], "compaction": {"through": 0, "decisions": [], "failures": {}},
              "operation": None}
    revision(record, "starter")
    if not synthetic and not practice and proctoring.enabled():
        record.update(stage="setup", proctor=proctoring.initial())
        event(record, "System check opened")
    else:
        event(record, "Session started")
    return record

def packed_challenge(record):
    public = ("id", "title", "description", "language", "minutes", "budget", "version", "published")
    return {**{key: record[key] for key in public},
            "cases": [{key: case[key] for key in ("id", "name", "args", "expected")} for case in record["cases"] if not case["hidden"]],
            "hidden_count": sum(case["hidden"] for case in record["cases"])}

def summary(record, evaluator=True):
    result = {"id": record["id"], "candidate": record["candidate"], "challenge": packed_challenge(record["challenge"]),
            "stage": record["stage"], "deadline": record["deadline"], "started": record["started"], "synthetic": record["synthetic"],
            "practice": bool(record.get("practice")), "score": grading.score(record), "used": grading.tokens(record),
            "turn_count": len(record["turns"]),
            "ended_at": record.get("ended_at"), "completion_reason": record.get("completion_reason"),
            "finalizing": bool(queued_submission(record)),
            "evaluation_error": (record.get("last_submission") or {}).get("error") if record["stage"] in ("complete", "expired") else None}
    if record.get("practice"):
        result["model"] = (record["turns"][-1].get("model") if record["turns"] else None) or intelligence.MODEL
    if record.get("proctor"):
        result["proctor"] = proctoring.status(record)
    if record.get("decision"):
        result["decision"] = record["decision"] if evaluator else {"action": record["decision"]["action"]}
    if evaluator and record.get("appeal"):
        # Lets the scorecard list surface open appeals without opening each attempt.
        result["appeal_state"] = record["appeal"]["state"]
    if evaluator and record.get("retest_of"):
        result["retest_of"] = record["retest_of"]
    result["review_required"] = grading.review_required(record)
    if not evaluator and record["stage"] in ("build", "debug"):
        result["score"] = grading.score({**record, "debug_results": [],
                                         "build_results": record["build_results"] if record["stage"] == "debug" else []})
    if record.get("training_round"):
        result["training_round"] = record["training_round"]
    if evaluator:
        usage = grading.token_metrics(record)
        result.update(saved=usage["estimated_saved"], token_metrics=usage)
        result.update(grading.review_counts(record))
        result.update(model=record.get("ai_model") or result.get("model") or intelligence.MODEL,
                      build_counts=counts(record["build_results"]), debug_counts=counts(record["debug_results"]),
                      run_count=len(record["published_runs"]), revision_count=len(record["revisions"]))
        if "report" in record:
            report = record["report"]
            result["report"] = {k: v for k, v in report.items() if not k.startswith("candidate_")}
            result.update({k: v for k, v in report.items() if k.startswith("candidate_")})
    return result

def view(record, evaluator=False):
    fields = ("code", "adapter", "revisions")
    runs = record["published_runs"]
    if not evaluator:
        # Older attempts stored hidden-test counts in the public run envelope.
        runs = [{**run, "counts": counts(run["cases"])} for run in runs]
    expose_results = evaluator or record["stage"] in ("complete", "expired")
    result = {**summary(record, evaluator=evaluator), **{key: record[key] for key in fields},
              "published_runs": runs, "session_revision": record.get("_revision", 0),
              "events": sorted(record["events"] + store.integrity_events(record["id"]), key=lambda item: item["at"]),
              "busy": bool(active_operation(record)), "server_now": time.time(),
              "can_use_ai": bool(record.get("workspace_key") or os.getenv("GROQ_API_KEY")), "model": record.get("ai_model", intelligence.MODEL),
              "checkpoints": {name: record.get(name + "_revision") for name in ("build", "debug")},
              "build_counts": counts(record["build_results"] if expose_results or record["stage"] == "debug" else []),
              "debug_counts": counts(record["debug_results"] if expose_results else [])}
    queued = queued_submission(record)
    if queued or record.get("last_submission"):
        result["submission"] = ({"id": queued["id"], "state": "working", "waiting": not queued.get("worker")}
                                if queued else record["last_submission"])
    if record.get("appeal"):
        # Candidates see only whether their appeal is open or resolved, not reviewer notes.
        result["appeal"] = record["appeal"] if evaluator else {key: record["appeal"][key] for key in ("state", "at")}
    if evaluator:
        result.update(turns=record["turns"], compaction=record["compaction"], build_results=record["build_results"],
                      debug_results=record["debug_results"], note=record.get("note", ""))
    else:
        public_turn_fields = ("id", "request_id", "at", "prompt", "message", "code", "model", "revision_id", "evidence", "stage")
        result["turns"] = [{**{key: turn[key] for key in public_turn_fields if key in turn},
                            "usage": {key: turn["usage"][key] for key in ("input", "output")}} for turn in record["turns"]]
        if record["stage"] == "setup" or record.get("completion_reason") == "not_started":
            result.update(code="", adapter="", revisions=[], challenge={**result["challenge"], "description": "", "cases": []})
            if record["challenge"].get("full_duration"):
                result["challenge"] = {"id": "", "title": "Placement assessment", "description": "", "language": "",
                                       "minutes": record["challenge"]["minutes"], "cases": [], "hidden_count": 0,
                                       "budget": 0, "version": 0, "published": False}
        result["events"] = [{key: value for key, value in item.items() if key not in ("has_image", "has_clip", "characters", "milliseconds", "reviews", "organizer_id", "reviewer", "voided") and not (key == "reason" and ("organizer_id" in item or "reviewer" in item))}
                            for item in result["events"]]
    return result

def counts(results):
    return {"passed": sum(row["passed"] for row in results), "total": len(results)}

def save(record, notify_completion=False):
    if not store.save_session(record, notify_completion=notify_completion):
        raise HTTPException(409, "The session changed in another request. Refresh and retry.")

def session(key, access, request):
    record = store.get("sessions", key)
    if not record or record["synthetic"] or not hmac.compare_digest(record["access"], access or ""):
        raise HTTPException(404, "Candidate session could not be found.")
    if record.get("checkin_device") and accounts.digest(request.cookies.get(drives.DEVICE_COOKIE, "")) != record["checkin_device"]:
        raise HTTPException(404, "Resume in the browser that claimed your invitation.")
    if record.get("account_id"):
        user = accounts.current(request)
        if not user or user["id"] != record["account_id"]:
            raise HTTPException(404, "Candidate session could not be found.")
    return expire(record)

def awaiting_identity(record, now):
    state = record.get("proctor") or {}
    return ((state.get("identity") or {}).get("state") == "review"
            and now < state.get("window_closes", float("inf")))


def expire(record):
    if record["stage"] == "setup" and time.time() >= record["deadline"] and not awaiting_identity(record, time.time()):
        if "_revision" not in record:
            return expire(lookup("sessions", record["id"]))
        record.update(stage="expired", ended_at=record["deadline"], completion_reason="not_started")
        event(record, "System check expired before the assessment started")
        if not store.save_session(record):
            return lookup("sessions", record["id"])
        return record
    for _ in range(4):
        if (record["stage"] not in ("build", "debug") or time.time() < record["deadline"]
                or active_operation(record)):
            break
        if "_revision" not in record:
            record = lookup("sessions", record["id"])
            continue
        queue_submission(record, identifier(), final=True, automatic=True)
        if store.save_session(record):
            break
        record = lookup("sessions", record["id"])
    return record

def queued_submission(record):
    operation = record.get("operation")
    return operation if operation and operation["kind"] == "submit" and "final" in operation else None


def active_operation(record):
    return queued_submission(record) or (record["operation"] and record["operation"]["until"] > time.time())

def writable(record, request):
    if record["stage"] in ("complete", "expired", "disqualified") or time.time() >= record["deadline"]:
        raise HTTPException(409, "The assessment has ended. Your last applied revision is saved.")
    proctoring.require_pass(record, request)
    if active_operation(record):
        raise HTTPException(409, "Another operation is in progress.")

def lock(record, kind, request):
    writable(record, request)
    record["operation"] = {"id": identifier(), "kind": kind,
                           "until": time.time() + (95 if kind in ("prompt", "run") else 240)}
    save(record)

def clear(record):
    for _ in range(4):
        current = store.get("sessions", record["id"])
        if not current or (current.get("operation") or {}).get("id") != record["operation"]["id"]:
            return
        current["operation"] = None
        if store.save_session(current):
            return


def finish_locked(record, finish):
    for _ in range(4):
        current = lookup("sessions", record["id"])
        if (current.get("operation") or {}).get("id") != record["operation"]["id"]:
            return view(current)
        finish(current)
        current["operation"] = None
        if store.save_session(current):
            return view(expire(current))
    raise HTTPException(409, "The assessment changed while saving the result. Refresh and retry.")

def lookup(table, key):
    record = store.get(table, key)
    if not record:
        raise HTTPException(404, "Record not found")
    return record

def role(key, admin=False):
    configured = [os.getenv("ADMIN_ACCESS_KEY")]
    if not admin:
        configured.append(os.getenv("EVALUATOR_ACCESS_KEY"))
    if not any(value and hmac.compare_digest(value, key or "") for value in configured):
        raise HTTPException(403, "An authorized workspace access key is required.")

def workspace_scope(request, key, admin=False):
    if key:
        role(key, admin=admin)
        return None
    user = accounts.current(request)
    if not user:
        raise HTTPException(403, "Sign in to your workspace to continue.")
    if admin and user["role"] != "admin":
        raise HTTPException(403, "Only workspace administrators can do this.")
    if user["role"] not in ("admin", "evaluator"):
        raise HTTPException(403, "Only administrators and evaluators can view scorecards.")
    return user["workspace_id"]

def review_record(request, key, session_id):
    scope = workspace_scope(request, key)
    # Authorize and fetch the exact row in one query, including its reporting context.
    rows = store.evaluation_records(scope, attempt_id=session_id)
    if not rows:
        raise HTTPException(404, "Record not found")
    record, report = rows[0]
    return expire(record), report

class Join(BaseModel):
    candidate: str = Field(min_length=1, max_length=80)
    @field_validator("candidate")
    @classmethod
    def strip_name(cls, value):
        if not value.strip():
            raise ValueError("Enter a candidate name")
        return value.strip()

class Draft(BaseModel):
    code: str | None = Field(default=None, max_length=16000)
    adapter: str | None = Field(default=None, max_length=4000)
    stage: Literal["build", "debug"] | None = None

class Submission(Draft):
    request_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    stage: Literal["build", "debug"]
    revision_id: str | None = Field(default=None, max_length=64)


class PublicRun(BaseModel):
    request_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    revision_id: str = Field(min_length=1, max_length=64)
    stage: Literal["build", "debug"]


class Prompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=5000)
    evidence_id: str | None = Field(default=None, max_length=60)
    request_id: str = Field(default="", max_length=64)
    revision_id: str | None = Field(default=None, max_length=64)

class Integrity(BaseModel):
    type: Literal["Tab switched", "Paste detected", "Paste blocked", "Connection lost", "Connection restored"]
    id: str | None = Field(default=None, pattern=r"^[a-f0-9-]{36}$")
    observed_at: float | None = Field(default=None, allow_inf_nan=False)

class Notes(BaseModel):
    note: str = Field(max_length=3000)

class Adjustment(BaseModel):
    level: int = Field(ge=0, le=2)
    reason: str = Field(min_length=5, max_length=500)

@contextlib.asynccontextmanager
async def lifespan(app):
    # Workers require only local runtime files. Overlap compilation with the
    # database handshake, but never serve requests before schema setup succeeds.
    started = time.monotonic()
    if os.getenv("PROOFLOOP_WASI_DIR"):
        from . import wasi_pool
        wasi_pool.prewarm()
    await asyncio.to_thread(store.startup, pooled=True)
    app.state.database_startup_ms = round((time.monotonic() - started) * 1000)
    app.state.race_updates = RaceUpdates()
    race_relay = asyncio.create_task(app.state.race_updates.relay(store.DATABASE_URL))
    mail_worker = asyncio.create_task(notifications.worker()) if notifications.mail_mode() != "disabled" else None
    assessment_workers = []
    if os.getenv("PROOFLOOP_ASSESSMENT_WORKER", "1") == "1":
        assessment_workers = start_assessment_workers()
    try:
        yield
    finally:
        workers = [*assessment_workers, *(task for task in (race_relay, mail_worker) if task is not None)]
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await asyncio.to_thread(store.close_pool)
        proctoring.shutdown_images()

app = FastAPI(title="ProofLoop Assessment API", lifespan=lifespan)
app.include_router(accounts.router)
app.include_router(provider_settings.router)
app.include_router(google_login.router)
app.include_router(drives.router)
app.include_router(operations.router)
app.include_router(pilots.router)
app.include_router(training.router)
app.include_router(races.router)
app.include_router(circuit_coach.router)

@app.middleware("http")
async def verify_proxy(request: Request, call_next):
    token = os.getenv("PROOFLOOP_PROXY_TOKEN")
    incoming = request.headers.get("X-ProofLoop-Proxy", "")
    probe = request.method == "GET" and request.url.path == "/healthz"
    if token and not probe and not hmac.compare_digest(token, incoming):
        return Response(status_code=403)
    response = await call_next(request)
    response.headers["X-ProofLoop-API"] = "1"
    return response

CandidateKey = Annotated[str | None, Header(alias="X-Session-Key")]
AdminKey = Annotated[str | None, Header(alias="X-Workspace-Key")]
GroqKey = Annotated[str | None, Header(alias="X-Groq-Key")]

@app.get("/healthz", include_in_schema=False)
def readiness():
    with store.db() as connection:
        connection.execute("SELECT 1").fetchone()
    return {"status": "ok"}

@app.get("/health")
def health():
    runner_name = runner.backend()
    return {"status": "ok", "model": intelligence.MODEL, "provider_configured": bool(os.getenv("GROQ_API_KEY")),
            "database_startup_ms": getattr(app.state, "database_startup_ms", None),
            "cache": cache.status(), "runner": runner_name, "runner_warm": runner.warm_status(), "release": os.getenv("PROOFLOOP_RELEASE"),
            "database": "postgres" if store.DATABASE_URL else "sqlite"}


@app.post("/v1/internal/notifications")
def dispatch_notifications(request: Request, readiness: bool = False):
    secret = os.getenv("PROOFLOOP_CRON_SECRET", "")
    if not secret or not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + secret):
        raise HTTPException(401, "Scheduler authentication required.")
    if readiness:
        return {"database": "postgres" if store.DATABASE_URL else "sqlite", "connections": store.DATABASE_STARTUP,
                "email_mode": notifications.mail_mode()}
    return {"deadlines_queued": process_due_assessments("deadline"), "processed": notifications.drain()}

@app.get("/v1/challenges")
def challenges():
    # Read one small revision row so published edits invalidate every API replica.
    identity = [store.challenge_catalog_revision()] if cache.enabled() else None
    if identity is not None:
        cached = cache.exchange("catalog", identity)
        if cached is not None:
            return cached
    results = [packed_challenge(record) for record in store.collection("challenges") if record["published"]]
    if identity is not None and identity[0] == store.challenge_catalog_revision():
        cache.exchange("catalog", identity, results, ttl=900)
    return results

@app.post("/v1/drives/{drive_id}/readiness")
def event_readiness(drive_id: str, request: Request):
    user = accounts.require(request, admin=True)
    with store.db() as connection:
        _, _, opens, closes, encoded = drives.owned_drive(connection, user["workspace_id"], drive_id)
        seats = connection.execute(store.sql("SELECT count(*) FROM drive_invites WHERE drive_id = ?"),
                                   (drive_id,)).fetchone()[0]
    accounts.limit(request, "readiness", 2, 60, subject=drive_id)
    import json
    pool = json.loads(encoded)
    duration = max(task["minutes"] for task in pool.values()) * 60
    full = drives.full_duration(pool)
    if opens <= time.time() < closes + (duration if full else 0):
        raise HTTPException(409, "Checks are disabled during the event to keep grading capacity available.")
    if runner.backend() == "Vercel Sandbox":
        raise HTTPException(503, "The fallback runner is active. Check sandbox quotas before starting a large drive.")
    started = time.monotonic()
    model, api_key = provider_settings.resolve(user["workspace_id"])
    if api_key:
        provider_settings.verify(model, api_key)
    # Only verify frozen copies, never live drafts or candidate submissions.
    cases = 0
    for task in pool.values():
        result = verify_challenge(task)
        cases += result["build_passed"] + result["debug_case_count"]
    drives.cache_problem_pool(user["workspace_id"], drive_id, pool)
    return {"runner": runner.backend(), "cases": cases, "seconds": round(time.monotonic() - started, 1),
            "database": "PostgreSQL" if store.DATABASE_URL else "SQLite",
            "provider": bool(api_key), "model": model, "email": notifications.mail_mode(),
            "seats": seats, "latest_start": closes if full else closes - duration}


@app.get("/v1/admin/challenges")
def admin_index(request: Request, key: AdminKey = None):
    scope = workspace_scope(request, key, admin=True)
    return list(store.workspace_challenges(scope).values()) if scope else store.collection("challenges")


@app.post("/v1/admin/challenges/generate")
def admin_generate(payload: ChallengeBrief, request: Request):
    user = accounts.require(request, admin=True)
    accounts.limit(request, "challenge-generation:" + user["id"], 8)
    return generate_challenge(payload, *provider_settings.resolve(user["workspace_id"]))


@app.post("/v1/admin/challenges/validate")
def admin_validate(payload: Challenge, request: Request):
    user = accounts.require(request, admin=True)
    accounts.limit(request, "challenge-validation:" + user["id"], 20)
    return verify_challenge(payload.model_dump())

@app.put("/v1/admin/challenges/{slug}")
def admin_save(slug: str, payload: Challenge, request: Request, key: AdminKey = None):
    scope = workspace_scope(request, key, admin=True)
    if scope is None:
        raise HTTPException(403, "Publish global assessments from ProofLoop Operations.")
    previous = store.workspace_challenges(scope).get(slug)
    record = prepare_challenge(slug, payload, previous)
    store.write_workspace_challenge(scope, record)
    return record

@app.post("/v1/challenges/{slug}/join", status_code=201)
def join(slug: str, payload: Join, request: Request):
    accounts.limit(request, "guest-practice", 150, 300)
    record = lookup("challenges", slug)
    if not record["published"]:
        raise HTTPException(404, "Challenge is not published.")
    instance = initial(record, payload.candidate, practice=True)
    store.create_session(instance)
    return {"access": instance["access"], "session": view(instance)}

@app.post("/v1/check-in/begin")
def begin_drive(payload: drives.CheckIn, request: Request, response: Response):
    record = expire(drives.redeem(payload, request, response, initial))
    return {"access": record["access"], "session": view(record)}

@app.get("/v1/candidate")
def candidate_workspace(request: Request):
    user = accounts.require_candidate(request)
    attempts = sorted(store.candidate_records(user["id"]), key=lambda row: row["started"], reverse=True)
    return {"challenges": challenges(),
            "attempts": [summary(expire(row), evaluator=False) for row in attempts],
            "training": training.learner_rounds(user["id"])}

@app.post("/v1/candidate/challenges/{slug}")
def start_candidate_attempt(slug: str, request: Request):
    user = accounts.require_candidate(request)
    challenge = store.get("challenges", slug)
    if not challenge or not challenge["published"]:
        raise HTTPException(404, "This challenge is not available.")
    record = initial(challenge, user["name"], practice=True)
    record["account_id"] = user["id"]
    attempt = store.create_candidate_attempt(record, user["workspace_id"], user["id"])
    return {"access": attempt["access"], "session": view(attempt)}

@app.get("/v1/candidate/attempts/{session_id}")
def candidate_attempt(session_id: str, request: Request):
    user = accounts.require(request)
    record = store.get("sessions", session_id)
    if not record or record.get("account_id") != user["id"]:
        raise HTTPException(404, "Candidate session could not be found.")
    return {"access": record["access"], "session": view(expire(record))}

@app.get("/v1/sessions/{key}")
def read(key: str, request: Request, tasks: BackgroundTasks, access: CandidateKey = None):
    record = session(key, access, request)
    schedule_submission(tasks, record)
    return view(record)

@app.put("/v1/sessions/{key}/draft")
def draft(key: str, payload: Draft, request: Request, access: CandidateKey = None):
    record = session(key, access, request)
    writable(record, request)
    if payload.stage and payload.stage != record["stage"]:
        raise HTTPException(409, "This draft belongs to the previous round.")
    require_saved_source(record, payload)
    return {"saved": True}


def require_saved_source(record, payload):
    # Older clients may still send file contents. They can confirm, but cannot overwrite, the saved revision.
    for field in ("code", "adapter"):
        text = getattr(payload, field)
        if text is not None and text != record[field]:
            raise HTTPException(409, "Assessment code is read-only. Apply an AI proposal to update it.")

@app.post("/v1/sessions/{key}/integrity", status_code=204)
def integrity(key: str, payload: Integrity, request: Request, access: CandidateKey = None):
    record = session(key, access, request)
    if record.get("practice"):
        return Response(status_code=204)
    now = time.time()
    if payload.observed_at is not None:
        if record["started"] - 5 <= payload.observed_at <= min(now + 5, record["ended_at"] if record.get("ended_at") else record["deadline"]):
            store.record_integrity(key, payload.id or identifier(), payload.type, now, payload.observed_at)
    elif record["stage"] in ("build", "debug") and now < record["deadline"]:
        store.record_integrity(key, payload.id or identifier(), payload.type, now, None)
    return Response(status_code=204)


@app.post("/v1/sessions/{key}/proctor/ready")
def proctor_ready(key: str, payload: proctoring.BrowserCheck, request: Request, access: CandidateKey = None):
    for _ in range(4):
        record = session(key, access, request)
        state = record.get("proctor")
        if not state or record["stage"] not in ("setup", *proctoring.ACTIVE_STAGES) or time.time() >= record["deadline"]:
            return {"session": view(record)}
        if not (payload.camera and payload.fullscreen and payload.visible and payload.lighting_ok):
            raise HTTPException(422, "Turn on your camera, improve the lighting and enter full screen.")
        if not (payload.mic_ok and payload.vision_ok and payload.single_display and payload.extensions_checked):
            raise HTTPException(422, "Complete the microphone, camera, display and extension checks.")
        if not (payload.mic_live and payload.screen_shared):
            raise HTTPException(422, "Keep your microphone on and share your entire screen to continue.")
        now = time.time()

        def claim_session():
            # Claimed only after every check passes, so a rejected photo never locks the
            # attempt to a browser that has not started. A paused attempt has no live work, so
            # a candidate who closed the tab can resume it from a new tab straight away.
            stale = 0 if state["state"] == "paused" else proctoring.PRESENCE_STALE
            held = store.claim_presence(key, payload.client, now, stale)
            if held is False:
                blocked_second_session(key, access, request)
                raise HTTPException(409, "This assessment is already open in another browser or device. "
                                         "Continue there, or close it and wait a minute before starting here.")
            return held

        media = []
        if record["stage"] == "setup":
            if not payload.consent:
                raise HTTPException(422, "Acknowledge the camera and incident evidence notice to start.")
            identity = (state.get("identity") or {}).get("state")
            if identity == "review":
                # Submitted photos stay as they are; new ones cannot replace an ID under review.
                claim_session()
                return {"session": view(record)}
            if identity != "approved":
                media = proctoring.room_evidence(record, payload, time.time())
            if time.time() >= record["deadline"]:
                return {"session": view(expire(record))}
            claim_session()
            if state.get("identity", {}).get("state") == "review":
                # The test cannot start until a reviewer approves the ID. The timer has not started.
                event(record, "Identity submitted for organizer review")
                if store.save_session(record, media=media):
                    return {"session": view(record)}
                continue
            event(record, "Microphone signal, camera, lighting and full screen checked. Candidate confirmed one display and extensions disabled.", client_reported=True)
            proctoring.begin(record, payload.client, time.time())
        elif (claim := claim_session()) is None and state["state"] == "active" and state["client"] == payload.client:
            return {"session": view(record), "pass": proctoring.issue(record)}
        else:
            if state.get("client") != payload.client:
                # The previous tab was closed or stopped responding. Leaving was already recorded
                # by that tab when it could; moving sessions is noted for reviewers, not counted.
                event(record, "Assessment moved to a new browser session",
                      silent_seconds=round(now - claim[1]) if claim else None, client_reported=False)
            if record["stage"] != "disqualified":
                proctoring.resume(record, payload.client)
                event(record, "Proctor checks restored")
        if store.save_session(record, media=media, notify_completion=record["stage"] == "disqualified"):
            result = {"session": view(record)}
            if record["stage"] != "disqualified":
                result["pass"] = proctoring.issue(record)
            return result
    raise HTTPException(409, "The check changed in another window. Try again.")


class Waiting(BaseModel):
    client: str = Field(pattern=r"^[a-f0-9-]{36}$")


@app.post("/v1/sessions/{key}/proctor/waiting")
def proctor_waiting(key: str, payload: Waiting, request: Request, access: CandidateKey = None):
    """Polled while the candidate waits for ID approval. Keeps their session claim and returns the status."""
    record = session(key, access, request)
    state = record.get("proctor") or {}
    if record["stage"] == "setup" and (state.get("identity") or {}).get("state") in ("review", "approved"):
        if store.claim_presence(key, payload.client, time.time(), proctoring.PRESENCE_STALE) is False:
            raise HTTPException(409, "This assessment is already open in another browser or device.")
    return view(record)


def blocked_second_session(key, access, request):
    """Record a refused second session against the attempt. It adds a warning but never pauses the live session."""
    for _ in range(4):
        record = session(key, access, request)
        state = record["proctor"]
        if record["stage"] not in proctoring.ACTIVE_STAGES or state["state"] != "active":
            return
        if state.get("duplicate_reported_for") == state.get("client"):
            return
        state["duplicate_reported_for"] = state.get("client")
        if not proctoring.register(record, proctoring.Incident(id=str(uuid.uuid4()), kind="duplicate_session"), time.time()):
            return
        if store.save_session(record, notify_completion=record["stage"] == "disqualified"):
            return


@app.post("/v1/sessions/{key}/proctor/heartbeat")
def proctor_heartbeat(key: str, payload: proctoring.BrowserCheck, request: Request, access: CandidateKey = None):
    record = session(key, access, request)
    state = record.get("proctor")
    live = (state and record["stage"] in proctoring.ACTIVE_STAGES and time.time() < record["deadline"]
            and state.get("client") == payload.client)
    if live:
        # The holder keeps its claim while paused, so a paused tab is never taken over.
        if (not store.renew_presence(key, payload.client, time.time())
                and store.claim_presence(key, payload.client, time.time(), proctoring.PRESENCE_STALE) is False):
            raise HTTPException(423, "This assessment continued in another browser session.")
    if (not live or state["state"] != "active"
            or not proctoring.valid_pass(record, request, allow_expired=True)
            or not (payload.camera and payload.fullscreen and payload.visible
                    and payload.mic_live and payload.screen_shared)):
        raise HTTPException(423, "Recheck the camera, microphone, screen sharing and full screen to continue.")
    return {"pass": proctoring.issue(record)}


@app.post("/v1/sessions/{key}/proctor/incident")
def proctor_incident(key: str, payload: proctoring.Incident, request: Request, access: CandidateKey = None):
    for _ in range(4):
        record = session(key, access, request)
        if any(row.get("incident_id") == payload.id for row in record["events"]):
            return {"session": view(record), "receipt": "duplicate"}
        if (not record.get("proctor") or record["stage"] not in proctoring.ACTIVE_STAGES
                or time.time() >= record["deadline"] or not proctoring.valid_pass(record, request, allow_expired=True)):
            return {"session": view(record), "receipt": "stale"}
        evidence = proctoring.register(record, payload, time.time())
        if not evidence:
            return {"session": view(record), "receipt": "suppressed"}
        if store.save_session(record, notify_completion=record["stage"] == "disqualified",
                              media=evidence if isinstance(evidence, list) else (),
                              notify_phone_review=payload.kind == "phone_visible"):
            return {"session": view(record), "receipt": "saved"}
    raise HTTPException(409, "The incident could not be saved. Try again.")

def public_results(rows):
    return [row for row in rows if not row["hidden"]]

def selected_evidence(record, evidence_id):
    if not evidence_id:
        return []
    revision_id = record["revisions"][-1]["id"]
    for run in reversed(record["published_runs"]):
        if run["stage"] != record["stage"] or run["revision_id"] != revision_id:
            continue
        for row in run["cases"]:
            if row["id"] == evidence_id and not row["passed"]:
                return [{**{key: row[key] for key in ("id", "name", "args", "expected", "actual", "error")},
                         "run_id": run["id"], "revision_id": run["revision_id"]}]
        break
    return []

@app.post("/v1/sessions/{key}/estimate")
def estimate(key: str, payload: Prompt, request: Request, access: CandidateKey = None):
    record = session(key, access, request)
    writable(record, request)
    evidence = selected_evidence(record, payload.evidence_id)
    guardrail = intelligence.prompt_guardrail(record, payload.prompt, evidence)
    if guardrail:
        return {"context": {"compact": 0}, "hint": guardrail, "guardrail": guardrail, "budget": {"can_send": False}}
    _, receipt, _ = intelligence.context(record, payload.prompt, evidence)
    quote = intelligence.budget_quote(record, receipt, grading.tokens(record))
    return {"context": {"compact": receipt["compact"]}, "hint": intelligence.prompt_hint(record, payload.prompt),
            "budget": {"can_send": quote["can_send"]}}

@app.post("/v1/sessions/{key}/prompt")
async def prompt(key: str, payload: Prompt, request: Request, access: CandidateKey = None, groq_key: GroqKey = None):
    return await capacity.prompts.call(_prompt, key, payload, request, access, groq_key)


def _prompt(key, payload, request, access, groq_key):
    record = session(key, access, request)
    if payload.request_id and any(turn.get("request_id") == payload.request_id for turn in record["turns"]):
        return view(record)
    writable(record, request)
    if payload.revision_id and payload.revision_id != record["revisions"][-1]["id"]:
        raise HTTPException(409, "The applied revision changed. Review the current file before sending.")
    if not payload.prompt.strip():
        raise HTTPException(422, "Enter a prompt.")
    evidence = selected_evidence(record, payload.evidence_id)
    if payload.evidence_id and not evidence:
        raise HTTPException(409, "Run tests on the current revision and attach a current failure.")
    if guidance := intelligence.prompt_guardrail(record, payload.prompt, evidence):
        if sum(item["type"] == "Prompt needs more detail" for item in record["events"]) < 50:
            event(record, "Prompt needs more detail")
            save(record)
        raise HTTPException(422, guidance)
    messages, comparison, _ = intelligence.context(record, payload.prompt, evidence)
    quote = intelligence.budget_quote(record, comparison, grading.tokens(record))
    if not quote["can_send"]:
        raise HTTPException(409, "The remaining budget is too small for this request. Try a shorter prompt.")
    api_key = provider_settings.for_attempt(record) or groq_key
    model = record.get("ai_model", intelligence.MODEL)
    lock(record, "prompt", request)
    try:
        message, code, usage = intelligence.generate(messages, api_key, quote["completion_cap"], model)
    except intelligence.AIError as error:
        clear(record)
        raise HTTPException(error.status, str(error), headers=error.headers) from error
    except Exception:
        clear(record)
        raise
    if record["stage"] == "debug" and len(code) > 4000:
        message, code = "The proposed adapter exceeded the file limit. Ask for a smaller repair.", ""
    if usage["input"] + usage["output"] > quote["remaining"]:
        message, code = "Actual provider usage reached the token budget. The proposal could not be applied.", ""
    turn = {"id": identifier(), "request_id": payload.request_id, "at": time.time(), "prompt": payload.prompt,
            "message": message, "code": code, "model": model, "usage": usage, "context": comparison,
            "evidence": evidence, "revision_id": record["revisions"][-1]["id"], "stage": record["stage"]}
    def finish(current):
        current["turns"].append(turn)
        current["compaction"] = intelligence.distill(current)
        event(current, "AI response received", turn_id=turn["id"], revision_id=turn["revision_id"])

    return finish_locked(record, finish)

@app.post("/v1/sessions/{key}/apply/{turn_id}")
def apply(key: str, turn_id: str, request: Request, access: CandidateKey = None):
    record = session(key, access, request)
    if any(item.get("turn_id") == turn_id and item["type"] == "Proposal applied" for item in record["events"]):
        return view(record)
    writable(record, request)
    turn = next((turn for turn in record["turns"] if turn["id"] == turn_id), None)
    if not turn or not turn["code"] or intelligence.turn_stage(turn) != record["stage"]:
        raise HTTPException(409, "This proposal cannot be applied.")
    if turn["revision_id"] != record["revisions"][-1]["id"]:
        raise HTTPException(409, "This proposal is based on an earlier revision. Ask the assistant to update it.")
    record["adapter" if record["stage"] == "debug" else "code"] = turn["code"]
    new_revision = revision(record, "AI proposal")
    event(record, "Proposal applied", turn_id=turn_id, revision_id=new_revision)
    save(record)
    return view(record)

def run_suite(record, cases, adapter=None):
    try:
        return runner.evaluate(record["code"], record["adapter"] if adapter is None else adapter, cases, record["challenge"]["language"])
    except runner.RunnerError as error:
        raise HTTPException(503, str(error)) from error

def log_run(record, rows, label):
    public = public_results(rows)
    run = {"id": identifier(), "at": time.time(), "stage": record["stage"], "label": label, "cases": public,
           "counts": counts(public), "revision_id": record["revisions"][-1]["id"]}
    record["published_runs"].append(run)
    event(record, label, run_id=run["id"], revision_id=run["revision_id"])

@app.post("/v1/sessions/{key}/run")
async def run(key: str, request: Request, access: CandidateKey = None, payload: PublicRun | None = None):
    return await capacity.public_runs.call(_run, key, request, access, payload)


def _run(key, request, access, payload=None):
    record = session(key, access, request)
    if payload:
        if any(run.get("request_id") == payload.request_id for run in record["published_runs"]):
            return view(record)
        if record["stage"] != payload.stage or record["revisions"][-1]["id"] != payload.revision_id:
            raise HTTPException(409, "The revision changed. Run the public tests on the current version.")
    lock(record, "run", request)
    suite = [row for row in record["challenge"]["cases"] if not row["hidden"] and (record["stage"] != "debug" or row["debug"])]
    try:
        identity = [record["id"], record["stage"], record["revisions"][-1]["id"],
                    runner.backend(), record["challenge"]["language"], record["code"], record["adapter"], suite]
        results = cache.exchange("public", identity)
        reused = results is not None
        if not reused:
            results = run_suite(record, suite)
            if all(not row.get("error") for row in results):
                cache.exchange("public", identity, results, ttl=120)
    except Exception:
        clear(record)
        raise
    def finish(current):
        log_run(current, results, "Public tests reused" if reused else "Public tests run")
        if payload:
            current["published_runs"][-1]["request_id"] = payload.request_id
    return finish_locked(record, finish)

def window_closes(record):
    return min((value for value in ((record.get("proctor") or {}).get("window_closes"), record.get("window_closes"))
                if value is not None), default=float("inf"))

def grade_submission(record, final, automatic=False):
    cases = record["challenge"]["cases"]
    # Deadlines apply to when the candidate submitted, not to when the grading queue reached it.
    received = (queued_submission(record) or {}).get("received_at", time.time())
    if record["stage"] == "build":
        results = run_suite(record, cases)
        log_run(record, results, "Build submitted")
        record["build_results"] = results
        record["build_revision"] = record["revisions"][-1]["id"]
        automatic = automatic or (not final and received >= record["deadline"])
        if not final and not automatic and all(row["passed"] for row in results):
            public_debug = [row for row in cases if row["debug"] and not row["hidden"]]
            adapter = runner.mutated_adapter(record["challenge"])
            reproduction = run_suite(record, public_debug, adapter)
            if not any(not row["passed"] and not row["error"] for row in reproduction):
                # Some valid solutions serialize to the same result from a different runtime type.
                fallback = ('return {"result": result};' if record["challenge"]["language"] == "javascript"
                            else 'return {"result": result}')
                adapter = runner.mutated_adapter({**record["challenge"], "regression": fallback})
                reproduction = run_suite(record, public_debug, adapter)
            # Queue and grading time come back to the candidate, but never past a hard window close.
            deadline = min(record["deadline"] + time.time() - received, window_closes(record))
            automatic = time.time() >= deadline
            if not automatic and any(not row["passed"] and not row["error"] for row in reproduction):
                record.update(adapter=adapter, stage="debug", deadline=deadline)
                new_revision = revision(record, "Injected regression")
                event(record, "Regression injected", revision_id=new_revision)
                log_run(record, reproduction, "Regression reproduced")
            elif not automatic:
                # A debug round without a failing case would award debug points for no repair.
                final = record["regression_review"] = True
                event(record, "Regression could not be reproduced", revision_id=record["revisions"][-1]["id"])
        if final or automatic:
            record["stage"] = "expired" if automatic else "complete"
    else:
        results = run_suite(record, [row for row in cases if row["debug"]])
        log_run(record, results, "Debug submitted")
        record["debug_results"] = results
        record["debug_revision"] = record["revisions"][-1]["id"]
        automatic = automatic or (not final and received >= record["deadline"])
        if all(row["passed"] for row in results) or final or automatic:
            record["stage"] = "expired" if automatic else "complete"
    if record["stage"] in ("complete", "expired"):
        adjudicated = {row["id"]: row for row in record.get("graded_rubric", []) if row["source"] == "Evaluator"}
        # The deterministic rubric produces the same points even if Laya is
        # unavailable. Run corroboration independently of candidate grading.
        defer = (bool(record["turns"]) and not record["synthetic"] and
                 os.getenv("PROOFLOOP_ASSESSMENT_WORKER", "1") != "0")
        rubric, record["laya_status"] = grading.rubric_score(record, use_laya=not defer)
        if defer and not any(row["points"] * 2 == row["maximum"] for row in rubric):
            record["laya_status"] = "automatic"
        elif defer:
            record.update(laya_status="queued", rubric_job={"until": time.time(), "attempts": 0})
        record["graded_rubric"] = [adjudicated.get(row["id"], row) for row in rubric]
        record["graded_turn_count"] = len(record["turns"])
        record["ended_at"] = record["deadline"] if automatic else (queued_submission(record) or {}).get("received_at", time.time())
        record["completion_reason"] = "time_limit" if automatic else "submitted"
        event(record, "Deadline submission evaluated" if automatic else "Assessment completed")


def queue_submission(record, request_id, final, automatic=False):
    revision_id = record["revisions"][-1]["id"]
    record["operation"] = {"id": request_id, "kind": "submit", "final": final, "automatic": automatic,
                           "revision_id": revision_id, "received_at": time.time(), "until": 0, "worker": None, "attempts": 0}
    event(record, "Deadline submission saved" if automatic else "Submission received", revision_id=revision_id)


def corroborate(record):
    job = record.get("rubric_job")
    if not job or job["until"] > time.time() or queued_submission(record):
        return
    owner = identifier()
    job.update(owner=owner, until=time.time() + 130, attempts=job["attempts"] + 1)
    if not store.save_session(record):
        return
    try:
        # A worker that crashed after claiming its third lease must not retry forever.
        if job["attempts"] > 3:
            rows, status = [], "unavailable"
        else:
            rows, status = grading.rubric_score(record)
    except Exception as error:
        logger.warning("Advisory grading failed (%s)", type(error).__name__)
        rows, status = [], "unavailable"
    for _ in range(4):
        current = store.get("sessions", record["id"])
        if not current or current.get("rubric_job", {}).get("owner") != owner:
            return
        if status == "unavailable" and job["attempts"] < 3:
            current["rubric_job"]["until"] = time.time() + 30 * job["attempts"]
        else:
            checks = {r["id"]: r for r in rows}
            for published in current["graded_rubric"]:
                check = checks.get(published["id"])
                if check and published["source"] != "Evaluator" and published["points"] == check["points"] and published.get("turn_id") == check.get("turn_id"):
                    for field in ("calibration", "model_check", "review", "confidence", "laya_suggested_points", "review_reason"):
                        published[field] = check.get(field)
            current["laya_status"] = status
            del current["rubric_job"]
            event(current, "Prompt rubric checked", source=status)
        if store.save_session(current):
            return


def process_due_assessments(kind):
    if kind == "rubric" and intelligence.laya_status() == "recovering":
        return 0
    keys = store.due_assessments(kind, time.time(), limit=1 if kind in ("submission", "rubric") else 128)
    # Optional model checks must yield CPU to synchronized submissions.
    if kind == "rubric" and keys and store.due_assessments("submission", time.time(), limit=1):
        return 0
    for key in keys:
        try:
            record = store.get("sessions", key)
            if record is None:
                continue
            if kind == "deadline":
                expire(record)
            elif kind == "rubric":
                corroborate(record)
            elif operation := queued_submission(record):
                process_submission(key, operation["id"])
        except Exception:
            logger.exception("Could not process a due assessment.")
    return len(keys)


def start_assessment_workers():
    return [asyncio.create_task(assessment_worker(kind)) for kind in ("deadline", "evidence", "rubric")] + [
        asyncio.create_task(submission_dispatcher())
    ]


async def submission_dispatcher():
    # The DB is the queue. Only claim jobs that can run now. The revision CAS in
    # process_submission arbitrates competing replicas and recovers expired leases.
    from concurrent.futures import ThreadPoolExecutor
    slots = capacity.setting("PROOFLOOP_GRADERS", 4, 16)
    pool = ThreadPoolExecutor(max_workers=slots, thread_name_prefix="grader")
    active = {}
    loop = asyncio.get_running_loop()

    def grade(key):
        try:
            record = store.get("sessions", key)
            if record and (operation := queued_submission(record)):
                process_submission(key, operation["id"])
        except Exception:
            logger.exception("Submission failed. The durable job will be retried.")

    try:
        while True:
            active = {k: f for k, f in active.items() if not f.done()}
            if len(active) < slots:
                try:
                    keys = await asyncio.to_thread(store.due_assessments, "submission", time.time(), slots * 2)
                except Exception:
                    logger.exception("Could not read the grading queue")
                    await asyncio.sleep(2)
                    continue
                for key in keys:
                    if key not in active:
                        active[key] = loop.run_in_executor(pool, grade, key)
                    if len(active) == slots:
                        break
            if active:
                await asyncio.wait(active.values(), timeout=0.35 if len(active) < slots else 2,
                                   return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.sleep(0.5)
    finally:
        await asyncio.to_thread(pool.shutdown, wait=True)


async def assessment_worker(kind):
    while True:
        try:
            if kind == "evidence":
                await asyncio.to_thread(store.purge_incident_images, time.time())
                await asyncio.sleep(3600)
                continue
            if kind == "rubric":
                count = await asyncio.to_thread(process_due_assessments, kind)
                await asyncio.sleep(0.1 if count else 3)
            else:
                await asyncio.sleep(2)
                await asyncio.to_thread(process_due_assessments, kind)
        except Exception:
            logger.exception("Assessment worker will retry.")
            await asyncio.sleep(10)

def schedule_submission(tasks, record):
    # A synchronous fallback for installations explicitly disabling the worker.
    if os.getenv("PROOFLOOP_ASSESSMENT_WORKER", "1") != "0":
        return
    operation = queued_submission(record)
    if operation and operation["until"] <= time.time():
        tasks.add_task(process_submission, record["id"], operation["id"])


def refresh_submission_lease(key, owner, stop):
    while not stop.wait(8):
        try:
            current = store.get("sessions", key)
            operation = current and queued_submission(current)
            if not operation or operation.get("worker") != owner:
                return
            operation["until"] = time.time() + SUBMISSION_LEASE
            store.save_session(current)
        except Exception:
            logger.warning("Could not renew the assessment submission lease.")


def complete_submission(current, request_id, result=None, error=None, original_events=0):
    automatic = bool(queued_submission(current).get("automatic"))
    outcome = {"id": request_id, "state": "failed" if error else "done"}
    if error:
        outcome["error"] = error
    record = result if result is not None else current
    if result is not None:
        record["events"] = current["events"] + result["events"][original_events:]
        if "proctor" in current:
            record["proctor"] = current["proctor"]
    record["_revision"] = current["_revision"]
    record["last_submission"] = outcome
    record.setdefault("submission_receipts", []).append(request_id)
    record["operation"] = None
    if error and automatic:
        record["evaluation_stage"] = current.get("evaluation_stage", current["stage"])
        record["stage"] = "expired"
        record["ended_at"] = record["deadline"]
        record["completion_reason"] = "time_limit"
        record["graded_rubric"], _ = grading.rubric_score(record, use_laya=False)
        record["laya_status"] = "review-required" if record["turns"] else "no-prompts"
        record["graded_turn_count"] = len(record["turns"])
        event(record, "Deadline evaluation needs review", revision_id=current["revisions"][-1]["id"])
    return store.save_session(record, notify_completion=record["stage"] in ("complete", "expired"))


def process_submission(key, request_id):
    record = store.get("sessions", key)
    operation = record and queued_submission(record)
    if not operation or operation["id"] != request_id or operation["until"] > time.time():
        return
    if operation["attempts"] >= SUBMISSION_MAX_TRIES:
        complete_submission(record, request_id, error=(
            "The deadline revision is saved. An evaluator can retry grading."
            if operation.get("automatic") else "Evaluation interrupted. Your revision is saved. Try submitting again."
        ))
        return
    worker = identifier()
    operation.update(worker=worker, until=time.time() + SUBMISSION_LEASE, attempts=operation["attempts"] + 1)
    if not store.save_session(record):
        return
    stop = Event()
    heartbeat = Thread(target=refresh_submission_lease, args=(key, worker, stop), daemon=True)
    heartbeat.start()
    error = None
    retry = False
    original_events = len(record["events"])
    try:
        if operation.get("automatic") and record["stage"] == "expired":
            record["stage"] = record["evaluation_stage"]
        grade_submission(record, operation["final"], operation.get("automatic", False))
    except HTTPException as failure:
        error = "The test runner couldn’t finish. Your revision is saved. Try submitting again."
        retry = failure.status_code == 503 and operation["attempts"] < 2
    except Exception:
        logger.exception("Assessment evaluation interrupted.")
        error = "Evaluation interrupted. Your revision is saved. Try submitting again."
    finally:
        stop.set()
        heartbeat.join()
    current = store.get("sessions", key)
    current_operation = current and queued_submission(current)
    if not current_operation or current_operation.get("worker") != worker:
        return
    if retry:
        current_operation.update(worker=None, until=time.time() + 3)
        store.save_session(current)
    else:
        if error and current_operation.get("automatic"):
            error = "The deadline revision is saved. The test runner could not finish grading it. An evaluator can review the saved work."
        # A camera event can advance the revision between reading and saving a
        # grade. Merge against the latest revision without re-executing the suite.
        for _ in range(5):
            result = None if error else copy.deepcopy(record)
            if complete_submission(current, request_id, result=result, error=error, original_events=original_events):
                break
            current = store.get("sessions", key)
            if not current or (queued_submission(current) or {}).get("worker") != worker:
                break


@app.post("/v1/sessions/{key}/submit")
def submit(key: str, request: Request, tasks: BackgroundTasks, final: bool = False,
           access: CandidateKey = None, payload: Submission | None = None):
    if payload is None:
        record = session(key, access, request)
        if record.get("proctor"):
            raise HTTPException(422, "Submit the current assessment revision from the workspace.")
        lock(record, "submit", request)
        try:
            grade_submission(record, final)
        except Exception:
            clear(record)
            raise
        record["operation"] = None
        save(record, notify_completion=record["stage"] in ("complete", "expired"))
        return view(record)

    for _ in range(4):
        record = session(key, access, request)
        operation = queued_submission(record)
        if operation or payload.request_id in record.get("submission_receipts", []):
            schedule_submission(tasks, record)
            return view(record)
        writable(record, request)
        if record["stage"] != payload.stage:
            raise HTTPException(409, "This assessment has moved to the next round. Refresh the workspace.")
        if payload.revision_id is not None and payload.revision_id != record["revisions"][-1]["id"]:
            raise HTTPException(409, "The applied revision has changed. Review the current code and submit again.")
        require_saved_source(record, payload)
        queue_submission(record, payload.request_id, final)
        if store.save_session(record):
            schedule_submission(tasks, record)
            return view(record)
    raise HTTPException(409, "The assessment changed while submitting. Try again.")

ReportSource = Literal["individual", "cohort", "placement", "practice", "synthetic"]


@app.get("/v1/evaluation")
def evaluation(request: Request, key: AdminKey = None, drive_id: str | None = None,
               source: ReportSource | None = None, group_id: str | None = None):
    scope = workspace_scope(request, key)
    args = (scope, drive_id, source, group_id)
    identity = None
    if cache.enabled():
        versions = store.evaluation_records(*args, fingerprint=True)
        if versions:
            identity = [args, versions]
            saved = cache.exchange("reports", identity)
            if saved is not None:
                return saved
    records = store.evaluation_records(*args)
    records.sort(key=lambda pair: pair[0]["started"], reverse=True)
    result = [summary({**expire(row), "report": report}) for row, report in records]
    if identity and result and all(row["stage"] in ("complete", "expired", "disqualified")
                                   and not row["finalizing"] for row in result):
        cache.exchange("reports", identity, result, ttl=60)
    return result

@app.get("/v1/evaluation/export.xlsx")
def download(request: Request, key: AdminKey = None, drive_id: str | None = None,
             source: ReportSource | None = None, group_id: str | None = None, attempt_id: str | None = None):
    scope = workspace_scope(request, key)
    records = store.evaluation_records(scope, drive_id, source, group_id, attempt_id=attempt_id)
    if attempt_id is not None and not records:
        raise HTTPException(404, "Record not found")
    return Response(grading.export({**expire(row), "report": report} for row, report in records),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="proofloop-scorecards.xlsx"'})

@app.get("/v1/evaluation/{session_id}")
def review(session_id: str, request: Request, tasks: BackgroundTasks, key: AdminKey = None):
    record, report = review_record(request, key, session_id)
    schedule_submission(tasks, record)
    return view({**record, "report": report}, evaluator=True)


@app.get("/v1/evaluation/{session_id}/incidents/{incident_id}/image")
def review_incident_image(session_id: str, incident_id: str, request: Request, key: AdminKey = None):
    review_record(request, key, session_id)
    if incident_id.startswith("clip-"):
        raise HTTPException(404)
    picture = store.incident_image(session_id, incident_id, time.time())
    if not picture:
        raise HTTPException(404, "The incident image is unavailable or has expired.")
    return Response(base64.b64decode(picture), media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@app.post("/v1/evaluation/{session_id}/retry")
def retry_evaluation(session_id: str, request: Request, tasks: BackgroundTasks, key: AdminKey = None):
    record, report = review_record(request, key, session_id)
    if (record["stage"] != "expired" or not record.get("evaluation_stage") or active_operation(record)
            or (record.get("last_submission") or {}).get("state") != "failed"):
        raise HTTPException(409, "This assessment has no failed deadline evaluation to retry.")
    queue_submission(record, identifier(), final=True, automatic=True)
    event(record, "Evaluator retried deadline grading", revision_id=record["revisions"][-1]["id"])
    save(record)
    schedule_submission(tasks, record)
    return view({**record, "report": report}, evaluator=True)

@app.put("/v1/evaluation/{session_id}/note")
def note(session_id: str, payload: Notes, request: Request, key: AdminKey = None):
    record, report = review_record(request, key, session_id)
    if active_operation(record):
        raise HTTPException(409, "The session is processing a request.")
    record["note"] = payload.note
    event(record, "Evaluator note saved")
    save(record)
    return {"saved": True}

class AttemptDecision(BaseModel):
    version: int = Field(ge=0)
    reason: str = Field(min_length=5, max_length=500)
    action: Literal["clear", "reject", "retest"]


@app.put("/v1/evaluation/{session_id}/decision")
def decide_attempt(session_id: str, payload: AttemptDecision, request: Request):
    user = accounts.require(request)
    record, report = review_record(request, None, session_id)
    if (record["_revision"] != payload.version or active_operation(record) or queued_submission(record)
            or record["stage"] not in ("complete", "expired", "disqualified") or record.get("decision")
            or (record.get("last_submission") or {}).get("state") == "failed"):
        raise HTTPException(409, "Attempt changed, already decided or still processing. Reopen the scorecard.")
    incidents = [e for e in record["events"] if e.get("incident_kind")]
    if not incidents and record["stage"] != "disqualified" and not record.get("regression_review"):
        raise HTTPException(422, "This attempt has no integrity signals.")
    if payload.action == "clear" and record["stage"] == "disqualified":
        raise HTTPException(422, "An interrupted attempt cannot be scored. Offer a retest instead.")
    if len(payload.reason.strip()) < 5:
        raise HTTPException(422, "Provide a specific reason.")
    commit_decision(record, session_id, payload.version, payload.action, payload.reason, user)
    return view({**record, "report": report}, evaluator=True)


def commit_decision(record, session_id, version, action, reason, user):
    now = int(time.time())
    decision = dict(action=action, reason=reason.strip(), by=user["id"], name=user["name"], at=now)
    if action == "retest":
        decision["replacement"] = identifier()
    record["decision"] = decision
    event(record, "Attempt decision", action=action, reviewer=user["name"], reason=decision["reason"])
    with store.db() as connection:
        import json
        data = json.dumps({k: v for k, v in record.items() if k != "_revision"})
        if not connection.execute(store.sql("UPDATE sessions SET data=?, revision=revision+1 WHERE id=? AND revision=?"),
                                  (data, session_id, version)).rowcount:
            raise HTTPException(409, "This attempt changed. Reopen the scorecard.")
        if action == "retest":
            drives.reinvite(connection, record, user, now)
    record["_revision"] += 1


@app.put("/v1/evaluation/{session_id}/rubric/{criterion_id}")
def adjust_rubric(session_id: str, criterion_id: str, payload: Adjustment, request: Request, key: AdminKey = None):
    record, report = review_record(request, key, session_id)
    if record.get("decision") or active_operation(record) or record["stage"] not in ("complete", "expired"):
        raise HTTPException(409, "Wait until the assessment has ended.")
    row = next((item for item in record.get("graded_rubric", []) if item["id"] == criterion_id), None)
    if not row:
        raise HTTPException(404, "Rubric criterion not found.")
    previous = row["points"]
    current = row["maximum"] * payload.level / 2
    if "original" not in row:
        row["original"] = {field: row[field] for field in ("points", "source", "reason")}
    row.update(points=current, source="Evaluator", reason=payload.reason, review=False)
    event(record, "Rubric adjusted", criterion=criterion_id, previous=previous, score=current, reason=payload.reason)
    save(record)
    return view({**record, "report": report}, evaluator=True)

@app.get("/v1/evaluation/{session_id}/incidents/{incident_id}/clip")
def review_incident_clip(session_id: str, incident_id: str, request: Request, key: AdminKey = None):
    review_record(request, key, session_id)
    clip = store.incident_image(session_id, "clip-" + incident_id, time.time())
    if not clip:
        raise HTTPException(404, "Recording unavailable or expired.")
    return Response(base64.b64decode(clip), media_type="image/webp",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


class IncidentReview(BaseModel):
    decision: Literal["cleared", "escalated"]
    reason: str = Field(min_length=8, max_length=500)
    version: int = Field(ge=0)


@app.put("/v1/evaluation/{session_id}/incidents/{incident_id}/review")
def review_signal(session_id: str, incident_id: str, payload: IncidentReview, request: Request):
    reviewer = accounts.require(request)
    if reviewer["role"] not in ("admin", "evaluator"):
        raise HTTPException(403, "Workspace reviewers only.")
    record, report = review_record(request, None, session_id)
    target = next((row for row in record["events"] if row.get("incident_id") == incident_id and row.get("incident_kind")), None)
    if not target:
        raise HTTPException(404, "Incident not found.")
    if record.get("decision") or active_operation(record) or payload.version != len(target.get("reviews", [])):
        raise HTTPException(409, "The assessment changed. Refresh the review and retry.")
    if len(payload.reason.strip()) < 8:
        raise HTTPException(422, "Include your reason for this decision.")
    target.setdefault("reviews", []).append({"decision": payload.decision, "reason": payload.reason.strip(),
                                             "at": time.time(), "by": reviewer["id"], "name": reviewer["name"]})
    if payload.decision == "cleared" and proctoring.void(record, incident_id, reviewer, time.time()):
        event(record, "Warning removed after review", incident_id=incident_id, reviewer=reviewer["name"])
    save(record)
    return view({**record, "report": report}, evaluator=True)


def require_reviewer(request, admin=False):
    reviewer = accounts.require(request, admin=admin)
    if reviewer["role"] not in ("admin", "evaluator"):
        raise HTTPException(403, "Workspace reviewers only.")
    return reviewer


class IdentityDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    reason: str = Field(min_length=5, max_length=500)


IDENTITY_GRACE = 15 * 60


@app.put("/v1/evaluation/{session_id}/identity")
def review_identity(session_id: str, payload: IdentityDecision, request: Request):
    """Reviewer check-in for identities the browser could not verify automatically."""
    reviewer = require_reviewer(request)
    record, report = review_record(request, None, session_id)
    identity = (record.get("proctor") or {}).get("identity")
    if not identity:
        raise HTTPException(404, "This attempt has no identity check.")
    if identity["state"] != "review":
        raise HTTPException(409, "Only an identity waiting for review can be decided. Use the attempt decision instead.")
    now = time.time()
    identity.update(state=payload.decision, review={"by": reviewer["id"], "name": reviewer["name"], "at": now,
                                                     "reason": payload.reason.strip()})
    event(record, "Identity " + payload.decision, reviewer=reviewer["name"], reason=payload.reason.strip())
    state = record["proctor"]
    if payload.decision == "approved" and record["stage"] == "setup":
        # The wait for approval must not cost the candidate their start.
        grace = now + IDENTITY_GRACE
        record["deadline"] = max(record["deadline"], min(grace, state.get("window_closes", grace)))
        if "start_closes" in state:
            state["start_closes"] = max(state["start_closes"], min(grace, state.get("window_closes", grace)))
    if payload.decision == "rejected" and record["stage"] in ("setup", *proctoring.ACTIVE_STAGES):
        # The reviewer's note stays private; the candidate sees a fixed reason.
        proctoring.terminate(record, "Your identity could not be verified.", now, cause="identity")
    save(record, notify_completion=record["stage"] == "disqualified")
    return view({**record, "report": report}, evaluator=True)


@app.get("/v1/evaluation/{session_id}/security-report")
def security_report(session_id: str, request: Request, key: AdminKey = None):
    record, report = review_record(request, key, session_id)
    return proctoring.security_report(record, report)


@app.get("/v1/proctoring/live")
def live_proctoring(request: Request, key: AdminKey = None):
    """Attempts with a browser session seen in the last ten minutes, for the live dashboard."""
    scope = workspace_scope(request, key)
    now = time.time()
    rows = [proctoring.live_row(record, seen_at, group, email, now)
            for record, seen_at, group, email in store.live_attempts(scope, now - 600)]
    return {"now": now, "attempts": rows}


class Appeal(BaseModel):
    reason: str = Field(min_length=20, max_length=2000)


APPEAL_DAYS = 14


@app.post("/v1/sessions/{key}/appeal")
def submit_appeal(key: str, payload: Appeal, request: Request, access: CandidateKey = None):
    record = session(key, access, request)
    rejected = (record.get("decision") or {}).get("action") == "reject"
    if record["stage"] != "disqualified" and not rejected:
        raise HTTPException(409, "Only a terminated or rejected attempt can be appealed.")
    if record.get("appeal"):
        raise HTTPException(409, "An appeal was already submitted for this attempt.")
    ended = max(record.get("ended_at") or 0, (record.get("decision") or {}).get("at") or 0) or time.time()
    if time.time() > ended + APPEAL_DAYS * 86400:
        raise HTTPException(410, f"Appeals close {APPEAL_DAYS} days after the attempt ends.")
    record["appeal"] = {"state": "open", "reason": payload.reason.strip(), "at": time.time()}
    event(record, "Candidate appeal submitted")
    save(record)
    return view(record)


class AppealDecision(BaseModel):
    decision: Literal["upheld", "overturned"]
    reason: str = Field(min_length=8, max_length=500)
    version: int = Field(ge=0)


@app.put("/v1/evaluation/{session_id}/appeal")
def resolve_appeal(session_id: str, payload: AppealDecision, request: Request):
    """Administrators resolve appeals. Overturning offers the candidate a fresh attempt."""
    reviewer = require_reviewer(request, admin=True)
    record, report = review_record(request, None, session_id)
    appeal = record.get("appeal")
    if not appeal:
        raise HTTPException(404, "This attempt has no appeal.")
    if appeal["state"] != "open" or record["_revision"] != payload.version:
        raise HTTPException(409, "The appeal changed. Reopen the scorecard.")
    appeal.update(state=payload.decision, resolution={"by": reviewer["id"], "name": reviewer["name"],
                                                      "at": time.time(), "reason": payload.reason.strip()})
    event(record, "Appeal " + payload.decision, reviewer=reviewer["name"], reason=payload.reason.strip())
    if payload.decision == "overturned" and (not record.get("decision") or record["decision"]["action"] == "reject"):
        commit_decision(record, session_id, payload.version, "retest", "Appeal overturned: " + payload.reason, reviewer)
    else:
        save(record)
    return view({**record, "report": report}, evaluator=True)


@app.delete("/v1/evaluation/{session_id}/evidence")
def delete_evidence(session_id: str, request: Request):
    """Deletes stored photos and clips for one attempt before the retention period ends."""
    admin = require_reviewer(request, admin=True)
    record, report = review_record(request, None, session_id)
    if record["stage"] in ("setup", *proctoring.ACTIVE_STAGES) and time.time() < record["deadline"]:
        raise HTTPException(409, "Wait until the attempt has ended.")
    if (record.get("appeal") or {}).get("state") == "open":
        raise HTTPException(409, "Resolve the open appeal before deleting its evidence.")
    for row in record["events"]:
        if row.get("has_image") or row.get("has_clip"):
            row.update(has_image=False, has_clip=False, evidence_deleted=True)
    event(record, "Evidence deleted", reviewer=admin["name"])
    save(record)
    removed = store.delete_incident_media(session_id)
    return {**view({**record, "report": report}, evaluator=True), "deleted": removed}


class LiveFrame(BaseModel):
    screen: str = Field(default="", max_length=200_000)
    camera: str = Field(default="", max_length=60_000)


@app.post("/v1/sessions/{key}/proctor/frame", status_code=204)
def proctor_frame(key: str, payload: LiveFrame, request: Request, access: CandidateKey = None):
    """Latest screen and camera image for live monitoring. Held in memory only, never stored."""
    if not proctoring.LIVE_FRAME_SECONDS:
        raise HTTPException(404, "Live monitoring is turned off.")
    record = session(key, access, request)
    state = record.get("proctor")
    if (not state or state["state"] != "active" or record["stage"] not in proctoring.ACTIVE_STAGES
            or time.time() >= record["deadline"] or not proctoring.valid_pass(record, request, allow_expired=True)):
        raise HTTPException(423, "Live monitoring is not active for this attempt.")
    screen = live_frames.jpeg(payload.screen, 150_000)
    camera = live_frames.jpeg(payload.camera, 45_000)
    if not screen and not camera:
        raise HTTPException(422, "Send a JPEG screen or camera frame.")
    live_frames.put(key, screen, camera)
    return Response(status_code=204)


@app.get("/v1/proctoring/live/{session_id}/{kind}.jpg")
def live_frame(session_id: str, kind: Literal["screen", "camera"], request: Request, key: AdminKey = None):
    scope = workspace_scope(request, key)
    if store.session_workspace(session_id) != scope:
        raise HTTPException(404, "Attempt not found.")
    image, at = live_frames.get(session_id, kind)
    if not image:
        raise HTTPException(404, "No live image yet.")
    return Response(image, media_type="image/jpeg", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "X-Captured-At": str(at)})
