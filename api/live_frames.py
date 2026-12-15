"""Latest live screen and camera frame per proctored attempt, for staff watching in real time.

Frames are kept only in this process's memory, overwritten by each new frame and dropped after
TTL seconds. They are never written to the database or kept as evidence. With several API
replicas, a frame is visible from the replica that received it; route staff and candidates of
one event to one replica, or keep the default single API process.
"""
import base64
import threading
import time

TTL = 90
# Bound memory: about 60 KB per screen frame and 15 KB per camera frame.
MAX_ATTEMPTS = 4000
MIN_INTERVAL = 3

_frames: dict[str, dict] = {}
_lock = threading.Lock()


def _prune(now):
    for key in [key for key, frame in _frames.items() if frame["at"] < now - TTL]:
        del _frames[key]
    if len(_frames) > MAX_ATTEMPTS:
        for key, _ in sorted(_frames.items(), key=lambda item: item[1]["at"])[:len(_frames) - MAX_ATTEMPTS]:
            del _frames[key]


def put(session_id, screen, camera, now=None):
    """Stores decoded JPEG bytes. Returns False when the previous frame is too recent."""
    now = now or time.time()
    with _lock:
        previous = _frames.get(session_id)
        if previous and previous["at"] > now - MIN_INTERVAL:
            return False
        _frames[session_id] = {"at": now, "screen": screen, "camera": camera}
        _prune(now)
    return True


def get(session_id, kind, now=None):
    now = now or time.time()
    with _lock:
        frame = _frames.get(session_id)
        if not frame or frame["at"] < now - TTL:
            return None, None
        return frame.get(kind), frame["at"]


def captured_at(session_id, now=None):
    now = now or time.time()
    with _lock:
        frame = _frames.get(session_id)
        return frame["at"] if frame and frame["at"] >= now - TTL else None


def jpeg(data, limit):
    """Decoded bytes of a base64 JPEG within `limit` bytes, or None."""
    if not data:
        return None
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        return None
    if len(raw) > limit or not (raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")):
        return None
    return raw


def clear():
    with _lock:
        _frames.clear()
