"""Server-side attempt policy for browser proctoring signals."""
import base64
import binascii
import hashlib
import hmac
import io
import os
from PIL import Image, ImageChops, ImageStat
import secrets
import multiprocessing
import threading
import time
from concurrent.futures import ProcessPoolExecutor, TimeoutError as FutureTimeout
from concurrent.futures.process import BrokenProcessPool
from typing import Annotated, Literal

from fastapi import HTTPException, Request

from . import live_frames
from pydantic import BaseModel, Field

# A candidate receives up to WARNING_LIMIT warnings. The next confirmed violation ends the attempt.
WARNING_LIMIT = 5
FLAG_LIMIT = WARNING_LIMIT
PASS_SECONDS = 40
IMAGE_RETENTION_DAYS = int(os.getenv("PROOFLOOP_EVIDENCE_RETENTION_DAYS", "30"))
# Seconds between live screen and camera images for staff. 0 turns live viewing off.
LIVE_FRAME_SECONDS = max(0, int(os.getenv("PROOFLOOP_LIVE_FRAME_SECONDS", "10")))
ACTIVE_STAGES = ("build", "debug")
LABELS = {
    "tab_hidden": "Switched tabs or hid the assessment page",
    "window_left": "Left the full-screen assessment",
    "extra_display": "An additional display was detected",
    "monitor_lost": "Local camera checks stopped",
    "camera_lost": "Camera was turned off or stopped providing video",
    "mic_lost": "Microphone was turned off or muted",
    "screen_share_lost": "Screen sharing stopped",
    "duplicate_session": "The assessment was opened in another tab or device",
    "connection_lost": "Internet connection was interrupted",
    "background_noise": "Sustained voices or noise near the candidate",
    "text_insert": "Blocked a paste, drop, or automated text insertion",
    "clipboard": "Blocked an attempt to copy or cut assessment content",
    "typing_burst": "Unusually fast typing reported",
    "lighting": "Camera image remained too dark or backlit",
    "background": "Sustained movement behind the candidate",
    "devtools_shortcut": "Developer Tools shortcut attempted",
    "face_missing": "Face out of the camera frame",
    "multiple_faces": "More than one person in the camera frame",
    "head_turned": "Sustained head turn away from the camera",
    "phone_visible": "Phone visible in the camera frame",
    "material_visible": "Possible book or printed text visible in the camera frame",
    "identity_mismatch": "The person on camera did not match the registered face",
}
Kind = Literal[
    "extra_display", "monitor_lost", "tab_hidden", "window_left", "camera_lost", "mic_lost", "screen_share_lost",
    "duplicate_session", "connection_lost", "background_noise", "text_insert", "clipboard", "typing_burst", "lighting",
    "background", "devtools_shortcut", "face_missing", "multiple_faces", "head_turned", "phone_visible", "material_visible",
    "identity_mismatch",
]
WINDOW_EXITS = {"tab_hidden", "window_left"}
# Signals that stop work until the candidate restores the required setup.
PAUSE = WINDOW_EXITS | {"camera_lost", "mic_lost", "screen_share_lost", "extra_display", "monitor_lost"}
# Signals that add a warning. Everything else is recorded for reviewer judgement only.
COUNTED = WINDOW_EXITS | {"text_insert", "phone_visible", "multiple_faces", "face_missing", "camera_lost",
                          "mic_lost", "screen_share_lost", "duplicate_session", "identity_mismatch"}
# A continuous episode reports once. These windows stop a burst of reports for the same episode
# from adding several warnings, while a new episode a few seconds later still counts.
COUNTED_COOLDOWN = 8
REVIEW_COOLDOWN = 60


class BrowserCheck(BaseModel):
    client: str = Field(pattern=r"^[a-f0-9-]{36}$")
    consent: bool = False
    camera: bool
    fullscreen: bool
    visible: bool
    lighting_ok: bool
    mic_ok: bool = False
    mic_live: bool = False
    screen_shared: bool = False
    online: bool = True
    vision_ok: bool = False
    single_display: bool = False
    extensions_checked: bool = False
    room_checked: bool = False
    room: str = Field(default="", max_length=320000)
    desk: str = Field(default="", max_length=320000)
    selfie: str = Field(default="", max_length=320000)
    id_photo: str = Field(default="", max_length=320000)
    # Results of the in-browser identity checks. Only these numbers leave the browser, never embeddings.
    face_distance: float | None = Field(default=None, ge=0, le=2)
    liveness: bool = False
    id_name_match: bool = False


class Incident(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    kind: Kind
    image: str | None = Field(default=None, max_length=144000)
    frames: list[Annotated[str, Field(max_length=32000)]] = Field(default_factory=list, max_length=12)
    characters: int | None = Field(default=None, ge=1, le=5000)
    milliseconds: int | None = Field(default=None, ge=1, le=3_600_000)
    # Browser time (epoch milliseconds) when the signal was first observed.
    observed_at: int | None = Field(default=None, ge=0)
    confidence: float | None = Field(default=None, ge=0, le=1)


def enabled():
    return os.getenv("PROOFLOOP_PROCTORING", "1") != "0"


def initial():
    return {"state": "setup", "exits": 0, "flags": 0}


def warnings_left(state):
    return max(0, WARNING_LIMIT - state["flags"])


def status(record):
    state = record.get("proctor")
    if not state:
        return None
    return {"state": state["state"], "exits": state["exits"], "flags": state["flags"],
            "flag_limit": FLAG_LIMIT, "warnings_left": warnings_left(state),
            "identity": (state.get("identity") or {}).get("state"),
            "live_frame_seconds": LIVE_FRAME_SECONDS,
            "identity_required": identity_required(),
            "reason": state.get("reason"), "retention_days": IMAGE_RETENTION_DAYS,
            "last_incident": state.get("last_incident"), "window_closes": state.get("window_closes"),
            **({"start_opens": state["start_opens"], "start_closes": state["start_closes"],
                "minutes": record["challenge"]["minutes"], "server_now": time.time()}
               if state["state"] == "setup" and "start_opens" in state else {})}


def check_start_window(record, now):
    state = record["proctor"]
    if now < state.get("start_opens", 0):
        raise HTTPException(403, "The assessment has not opened. Keep this tab open and start when it opens.")
    if now >= state.get("start_closes", float("inf")):
        raise HTTPException(410, "The start window has closed.")


def begin(record, client, now):
    check_start_window(record, now)
    record["started"] = now
    record["deadline"] = min(now + record["challenge"]["minutes"] * 60,
                             record["proctor"].get("window_closes", float("inf")))
    record["stage"] = "build"
    record["proctor"]["consented_at"] = now
    record["events"].append({"type": "Camera consent and assessment started", "at": now})
    resume(record, client)


def resume(record, client):
    record["proctor"].update(state="active", client=client, secret=secrets.token_hex(32), reason=None)


def issue(record):
    expiry = str(int(time.time()) + PASS_SECONDS)
    return expiry + "." + signature(record["proctor"]["secret"], expiry)


def signature(secret, expiry):
    return hmac.new(secret.encode(), expiry.encode(), hashlib.sha256).hexdigest()


def valid_pass(record, request, *, allow_expired=False):
    secret = record["proctor"].get("secret")
    token = request.headers.get("X-ProofLoop-Proctor", "")
    expiry, _, signed = token.partition(".")
    if not secret or len(signed) != 64 or not expiry.isascii() or not expiry.isdecimal() or len(expiry) > 12:
        return False
    return ((allow_expired or int(expiry) >= time.time()) and
            hmac.compare_digest(signature(secret, expiry).encode(), signed.encode()))


def require_pass(record, request):
    state = record.get("proctor")
    if state and (state["state"] != "active" or not valid_pass(record, request)):
        raise HTTPException(423, "Complete the camera and full-screen check to continue.")


def image_data(snapshot):
    if not snapshot:
        return None
    try:
        decoded = base64.b64decode(snapshot, validate=True)
    except (ValueError, binascii.Error):
        return None
    return snapshot if decoded.startswith(b"\xff\xd8\xff") and decoded.endswith(b"\xff\xd9") else None


def decode_frame(data, max_side):
    with Image.open(io.BytesIO(base64.b64decode(data, validate=True)), formats=["JPEG"]) as frame:
        if max(frame.size) > max_side or min(frame.size) < 64:
            raise ValueError("Unexpected image size")
        clean = frame.convert("RGB")
        clean.info.clear()
        return clean


def identity_required():
    return os.getenv("PROOFLOOP_IDENTITY_CHECK", "1") != "0"


# Another session may take over an attempt only after the holder has been silent this long.
# Heartbeats arrive every 10 seconds, so a live tab never goes stale.
PRESENCE_STALE = PASS_SECONDS + 5


class PhotoRejected(ValueError):
    """Picklable reason a setup photo was refused; the label names the photo, or "distinct"."""


def clean_setup_photos(entries):
    """Validate setup photos and re-encode them without metadata. Pure, so it can run in a worker process."""
    cleaned = []
    previous = None
    for label, data in entries:
        try:
            frame = decode_frame(data, 960)
            if min(frame.size) < 200 or max(frame.size) < 400:
                raise ValueError()
            preview = frame.convert("L").resize((64, 48))
            stats = ImageStat.Stat(preview)
            if stats.stddev[0] < 9 or not 32 < stats.mean[0] < 235:
                raise ValueError()
            if previous and ImageStat.Stat(ImageChops.difference(previous, preview)).mean[0] < 6:
                raise PhotoRejected("distinct")
            previous = preview
            output = io.BytesIO()
            frame.save(output, "JPEG", quality=78)
        except PhotoRejected:
            raise
        except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
            raise PhotoRejected(label) from None
        cleaned.append(base64.b64encode(output.getvalue()).decode())
    return cleaned


# Decoding and re-encoding images is CPU-bound and holds the GIL. When many candidates start
# together it would stall every other request in the process, so it runs in worker processes.
def _available_cpus():
    try:
        quota, period = open("/sys/fs/cgroup/cpu.max").read().split()
        if quota != "max":
            return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:
        return os.cpu_count() or 1


IMAGE_WORKERS = int(os.getenv("PROOFLOOP_IMAGE_WORKERS", str(max(0, min(4, _available_cpus() - 1)))))
IMAGE_TIMEOUT = 20
_image_pool = None
_image_pool_lock = threading.Lock()


class ImageBusy(Exception):
    """Image work did not finish in time; the caller should ask the client to retry."""


def _new_pool():
    # forkserver avoids forking a process whose other threads may hold locks (DB pool, workers).
    context = None if os.name == "nt" else multiprocessing.get_context("forkserver")
    return ProcessPoolExecutor(IMAGE_WORKERS, mp_context=context)


def offload(function, *args):
    global _image_pool
    if IMAGE_WORKERS <= 0:
        return function(*args)
    with _image_pool_lock:
        if _image_pool is None:
            _image_pool = _new_pool()
        pool = _image_pool
    try:
        return pool.submit(function, *args).result(timeout=IMAGE_TIMEOUT)
    except FutureTimeout:
        raise ImageBusy() from None
    except BrokenProcessPool:
        with _image_pool_lock:
            if _image_pool is pool:
                _image_pool = None
        pool.shutdown(wait=False, cancel_futures=True)
        return function(*args)


def shutdown_images():
    global _image_pool
    with _image_pool_lock:
        pool, _image_pool = _image_pool, None
    if pool:
        pool.shutdown(wait=False, cancel_futures=True)


def room_evidence(record, payload, now):
    check_start_window(record, now)
    if not payload.room_checked:
        raise HTTPException(422, "Finish the room and desk checks.")
    entries = [("Room", "Room check", payload.room), ("Desk", "Desk check", payload.desk)]
    if identity_required():
        if not payload.selfie or not payload.id_photo:
            raise HTTPException(422, "Capture your face photo and your photo ID to verify your identity.")
        entries += [("Face", "Identity photo", payload.selfie), ("ID", "Photo ID", payload.id_photo)]
    try:
        cleaned = offload(clean_setup_photos, [(label, data) for label, _, data in entries])
    except ImageBusy:
        raise HTTPException(503, "Many candidates are starting right now. Try again in a few seconds.",
                            headers={"Retry-After": "5"}) from None
    except PhotoRejected as rejected:
        if str(rejected) == "distinct":
            raise HTTPException(422, "Use a separate photo for each check.") from None
        raise HTTPException(422, f"Retake the {str(rejected).lower()} photo in good light.") from None
    photos = []
    for (label, title, _), jpeg in zip(entries, cleaned):
        uid = secrets.token_hex(16)
        photos.append((uid, jpeg, now + IMAGE_RETENTION_DAYS * 86400))
        record["events"].append({"type": title, "incident_id": uid, "has_image": True, "setup_photo": True,
                                 "identity": label in ("Face", "ID"), "client_reported": True, "at": now})
    if identity_required():
        record["proctor"]["identity"] = identity_outcome(payload, now)
    return photos


# Same thresholds as lib/face-identity.ts.
FACE_MATCH = 0.5
FACE_MISMATCH = 0.6


def identity_outcome(payload, now):
    """Auto-verify only a clear match; anything uncertain goes to a reviewer, never silently passes."""
    reasons = []
    if not payload.liveness:
        reasons.append("Liveness check not completed")
    if payload.face_distance is None:
        reasons.append("No face found on the ID")
    elif payload.face_distance > FACE_MISMATCH:
        reasons.append("Face did not match the ID photo")
    elif payload.face_distance > FACE_MATCH:
        reasons.append("Face match was uncertain")
    if not payload.id_name_match:
        reasons.append("Name on the ID was not readable or did not match")
    return {"state": "review" if reasons else "verified", "reasons": reasons, "submitted_at": now,
            "face_distance": None if payload.face_distance is None else round(payload.face_distance, 3),
            "liveness": payload.liveness, "name_match": payload.id_name_match}


def recording(frames):
    # Never serve a browser-supplied video container. Re-encode bounded silent frames.
    if len(frames) < 2:
        return None
    try:
        images = [decode_frame(frame, 320) for frame in frames]
        if any(image.size != images[0].size for image in images):
            return None
        output = io.BytesIO()
        images[0].save(output, "WEBP", save_all=True, append_images=images[1:], duration=250,
                       loop=0, quality=65, method=1)
        return base64.b64encode(output.getvalue()).decode()
    except (ValueError, OSError, KeyError, RuntimeError, Image.DecompressionBombError, SyntaxError):
        return None


def observed_time(incident, now):
    """Browser observation time in seconds, trusted only within a plausible window."""
    if incident.observed_at is None:
        return None
    seconds = incident.observed_at / 1000
    return seconds if now - 900 <= seconds <= now + 5 else None


def suppressed(events, incident, now):
    if incident.kind in PAUSE and incident.kind in COUNTED:
        # A pause is suppressed by the paused state itself; only guard against a duplicate
        # delivery of the same episode reported through two channels.
        window = 3
    else:
        window = COUNTED_COOLDOWN if incident.kind in COUNTED else REVIEW_COOLDOWN
    return any(row.get("incident_kind") == incident.kind and row["at"] > now - window for row in events)


def terminate(record, reason, now, cause="warnings"):
    state = record["proctor"]
    state.update(state="disqualified", reason=reason)
    record.update(stage="disqualified", ended_at=now, completion_reason="integrity_limit", operation=None)
    record["events"].append({"type": "Assessment terminated", "reason": reason, "at": now, "cause": cause,
                             "warnings": state["flags"], "termination": True})


def register(record, incident, now):
    state = record["proctor"]
    events = record["events"]
    if state["state"] != "active" or any(row.get("incident_id") == incident.id for row in events):
        return False
    if suppressed(events, incident, now):
        return False
    counted = incident.kind in COUNTED
    evidence = image_data(incident.image)
    expiry = now + IMAGE_RETENTION_DAYS * 86400
    media = [(incident.id, evidence, expiry)] if evidence else []
    try:
        clip = (offload(recording, incident.frames) if len(incident.frames) >= 2
                and sum(bool(e.get("has_clip")) for e in events) < 30 else None)
    except ImageBusy:
        clip = None  # Keep the still and the warning; the short clip is optional evidence.
    if clip:
        media.append(("clip-" + incident.id, clip, expiry))
    details = {"incident_id": incident.id, "incident_kind": incident.kind, "counted": counted,
               "has_clip": bool(clip), "has_image": bool(evidence), "client_reported": True, "at": now,
               "type": LABELS[incident.kind], "revision_id": record["revisions"][-1]["id"],
               "sequence": sum(1 for row in events if row.get("incident_kind")) + 1}
    if (observed := observed_time(incident, now)) is not None:
        details["observed_at"] = observed
    if incident.confidence is not None:
        details["confidence"] = round(incident.confidence, 3)
    if incident.kind == "typing_burst" and incident.characters and incident.milliseconds:
        details.update(characters=incident.characters, milliseconds=incident.milliseconds)
    if incident.kind in ("connection_lost", "background_noise", "face_missing") and incident.milliseconds:
        details["milliseconds"] = incident.milliseconds
    events.append(details)
    state["flags"] += int(counted)
    state["exits"] += int(incident.kind in WINDOW_EXITS)
    if counted:
        details["warning"] = state["flags"]
    state["last_incident"] = {"id": incident.id, "kind": incident.kind, "label": details["type"], "counted": counted,
                              "warning": details.get("warning"), "at": now}
    if state["flags"] > WARNING_LIMIT:
        terminate(record, f"{details['type']}. This was violation {state['flags']} after "
                          f"{WARNING_LIMIT} warnings.", now)
    elif incident.kind in PAUSE:
        state.update(state="paused", reason=LABELS[incident.kind])
    return media or True


def void(record, incident_id, reviewer, now):
    """Remove the warning of a counted incident a reviewer confirmed as a false positive."""
    target = next((row for row in record["events"] if row.get("incident_id") == incident_id), None)
    if not target or not target.get("counted") or target.get("voided"):
        return False
    target["voided"] = {"by": reviewer["id"], "name": reviewer["name"], "at": now}
    state = record.get("proctor") or {}
    if state and record["stage"] != "disqualified":
        state["flags"] = max(0, state["flags"] - 1)
    return True


def security_report(record, report=None):
    """Everything a reviewer needs to judge an attempt's integrity, in timeline order."""
    state = record.get("proctor") or {}
    incidents = [row for row in record["events"] if row.get("incident_kind")]
    by_kind = {}
    for row in incidents:
        entry = by_kind.setdefault(row["incident_kind"], {"label": LABELS[row["incident_kind"]], "count": 0,
                                                          "counted": row["incident_kind"] in COUNTED})
        entry["count"] += 1
    termination = next((row for row in record["events"] if row.get("termination")), None)
    offline_ms = sum(row.get("milliseconds") or 0 for row in incidents if row["incident_kind"] == "connection_lost")
    return {
        "session_id": record["id"],
        "candidate": record.get("candidate"),
        "candidate_email": (report or {}).get("candidate_email"),
        "stage": record["stage"],
        "state": state.get("state"),
        "started": record.get("started"),
        "ended": record.get("ended_at"),
        "warnings": state.get("flags", 0),
        "warning_limit": WARNING_LIMIT,
        "voided_warnings": sum(1 for row in incidents if row.get("voided")),
        "window_exits": state.get("exits", 0),
        "offline_seconds": round(offline_ms / 1000),
        "identity": state.get("identity"),
        "terminated": bool(termination),
        "termination": termination and {"reason": termination.get("reason"), "at": termination["at"],
                                         "warnings": termination.get("warnings"),
                                         "cause": termination.get("cause", "warnings")},
        "by_kind": by_kind,
        "timeline": [{
            "id": row["incident_id"], "sequence": row.get("sequence"), "kind": row["incident_kind"],
            "label": row["type"], "at": row["at"], "observed_at": row.get("observed_at"),
            "counted": row.get("counted", False), "warning": row.get("warning"),
            "voided": bool(row.get("voided")), "confidence": row.get("confidence"),
            "milliseconds": row.get("milliseconds"), "has_image": row.get("has_image", False),
            "has_clip": row.get("has_clip", False),
            "reviews": [{key: review[key] for key in ("decision", "reason", "at", "name")}
                        for review in row.get("reviews", [])],
        } for row in incidents],
        "appeal": record.get("appeal"),
        "decision": record.get("decision"),
        "retention_days": IMAGE_RETENTION_DAYS,
    }


def live_row(record, seen_at, group, email, now):
    state = record.get("proctor") or {}
    return {
        "id": record["id"], "candidate": record.get("candidate"), "candidate_email": email, "group": group,
        "stage": record["stage"], "state": state.get("state"), "warnings": state.get("flags", 0),
        "warning_limit": WARNING_LIMIT, "identity": (state.get("identity") or {}).get("state"),
        "last_incident": state.get("last_incident"), "deadline": record.get("deadline"),
        "seen_at": seen_at, "connected": now - seen_at <= 25, "frame_at": live_frames.captured_at(record["id"], now),
    }
