"""Best-effort Redis for derived results only. No raw keys or values leave the API."""
import base64
import hmac
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from functools import lru_cache

import redis
from cryptography.fernet import Fernet, InvalidToken

from .recovery import RecoveryGate

_local = secrets.token_bytes(32)
_gate = RecoveryGate()
_pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="redis")
_slots = BoundedSemaphore(12)
_LIFETIMES = {"reports": 60, "public": 120, "evidence": 900, "catalog": 900, "drive": 86400}
_TIMEOUT = 0.25


def enabled():
    return bool(os.getenv("REDIS_URL")) and _gate.available()


@lru_cache(maxsize=4)
def client(url):
    return redis.Redis.from_url(url, socket_connect_timeout=0.12, socket_timeout=0.15,
                                retry=redis.retry.Retry(redis.backoff.NoBackoff(), 0), max_connections=24)


def address(kind, identity):
    root = (os.getenv("PROOFLOOP_CACHE_SECRET") or os.getenv("PROOFLOOP_PROXY_TOKEN") or "").encode()
    if len(root) < 32:
        root = _local
    data = json.dumps([os.getenv("PROOFLOOP_RELEASE", "local"), kind, identity],
                      sort_keys=True, separators=(",", ":")).encode()
    digest = hmac.digest(root, b"proofloop/cache/v1/" + data, "sha256")
    name = "pl:v1:" + kind + ":" + digest.hex()
    return name, Fernet(base64.urlsafe_b64encode(hmac.digest(root, b"seal/" + digest, "sha256")))


def _execute(url, method, args):
    return getattr(client(url), method)(*args)


def _call(method, *args):
    # DNS, TLS and pool waits can outlive the Redis socket timeout. Retain
    # admission until the actual I/O finishes, even after our caller leaves.
    if not _slots.acquire(blocking=False):
        return None
    ticket = _gate.enter()
    if ticket is None:
        _slots.release()
        return None
    try:
        future = _pool.submit(_execute, os.environ["REDIS_URL"], method, args)
    except Exception:
        _slots.release()
        _gate.finish(ticket, False)
        return None
    future.add_done_callback(lambda _: _slots.release())
    try:
        result = future.result(timeout=_TIMEOUT)
    except Exception:
        _gate.finish(ticket, False)
        return None
    _gate.finish(ticket, True)
    return result


def exchange(kind, identity, value=None, ttl=0):
    if not enabled():
        return None
    if kind == "ping":
        return _call("ping")
    try:
        lifetime = _LIFETIMES[kind]
        name, cipher = address(kind, identity)
        if ttl:
            plain = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
            if len(plain) <= 1_000_000:
                _call("set", name, cipher.encrypt(plain), min(ttl, lifetime))
            return None
        blob = _call("get", name)
        if isinstance(blob, bytes) and len(blob) <= 1_334_000:
            # Enforce expiry even after a Redis restore or accidental TTL removal.
            return json.loads(cipher.decrypt(blob, ttl=lifetime))
    except (InvalidToken, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        # A single damaged entry is a miss. The caller can replace it safely.
        return None
    return None


def status():
    return "off" if not os.getenv("REDIS_URL") else "ready" if exchange("ping", []) else "bypassed"
