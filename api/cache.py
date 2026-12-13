"""Best-effort Redis for derived results only. No raw keys or values leave the API."""
import base64
import hmac
import json
import os
import secrets
import time
from functools import lru_cache

import redis
from cryptography.fernet import Fernet

_local = secrets.token_bytes(32)
_retry_at = 0.0


def enabled():
    return bool(os.getenv("REDIS_URL")) and time.monotonic() >= _retry_at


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


def exchange(kind, identity, value=None, ttl=0):
    global _retry_at
    if not enabled():
        return None
    try:
        conn = client(os.environ["REDIS_URL"])
        if kind == "ping":
            return conn.ping()
        name, cipher = address(kind, identity)
        if ttl:
            plain = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
            if len(plain) <= 1_000_000:
                conn.set(name, cipher.encrypt(plain), ex=ttl)
        else:
            blob = conn.get(name)
            if blob:
                return json.loads(cipher.decrypt(blob))
    except Exception:
        # Cache transport, configuration and codec failures must never block a score.
        _retry_at = time.monotonic() + 15
    return None


def status():
    return "off" if not os.getenv("REDIS_URL") else "ready" if exchange("ping", []) else "bypassed"
