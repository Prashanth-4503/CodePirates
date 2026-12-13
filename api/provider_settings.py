"""Workspace-scoped Groq credentials. Never serialize secrets in session data."""
import base64
import hmac
import os
import re
import time

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Body, HTTPException, Request

from . import accounts, intelligence, store

router = APIRouter(prefix="/v1/admin")
MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")


def cipher(workspace):
    root = os.getenv("PROOFLOOP_AI_KEY_SECRET") or os.getenv("PROOFLOOP_PROXY_TOKEN", "")
    if len(root) < 32:
        raise HTTPException(503, "Configure a stable server encryption secret before storing a key.")
    secret = hmac.digest(root.encode(), ("proofloop/groq/v1/" + workspace).encode(), "sha256")
    return Fernet(base64.urlsafe_b64encode(secret))


def read(connection, workspace):
    return connection.execute(store.sql(
        "SELECT model, encrypted, suffix, revision, updated FROM workspace_ai WHERE workspace_id = ?"
    ), (workspace,)).fetchone() or (intelligence.MODEL, "", "", 0, 0)


def token(workspace, encrypted):
    if not encrypted:
        return os.getenv("GROQ_API_KEY")
    try:
        return cipher(workspace).decrypt(encrypted.encode()).decode()
    except InvalidToken:
        raise HTTPException(503, "Ask your administrator to replace the workspace key.") from None


def resolve(workspace):
    with store.db() as connection:
        model, encrypted, *_ = read(connection, workspace)
    return model, token(workspace, encrypted)


def for_attempt(record):
    workspace = record.get("ai_workspace")
    if not workspace or not record.get("workspace_key"):
        return os.getenv("GROQ_API_KEY")
    with store.db() as connection:
        encrypted = read(connection, workspace)[1]
    if not encrypted:
        raise HTTPException(503, "The workspace key has been removed. Contact the organizer.")
    return token(workspace, encrypted)


def admin(request):
    user = accounts.require(request, admin=True)
    if user["demo"]:
        raise HTTPException(403, "Use a client workspace.")
    return user["workspace_id"]


@router.get("/models")
def settings(request: Request):
    workspace = admin(request)
    with store.db() as connection:
        model, encrypted, suffix, revision, updated = read(connection, workspace)
    return dict(models=MODELS, model=model, suffix=suffix, updated=updated, revision=revision,
                configured=bool(encrypted or os.getenv("GROQ_API_KEY")))


def verify(model, key):
    if not key:
        raise HTTPException(422, "Add a Groq API key first.")
    try:
        response = httpx.get("https://api.groq.com/openai/v1/models", timeout=8,
                             headers={"Authorization": "Bearer " + key})
        if response.status_code in (401, 403):
            raise HTTPException(422, "Groq rejected the key.")
        response.raise_for_status()
        if not any(row["id"] == model for row in response.json()["data"]):
            raise HTTPException(422, "This model is unavailable for the selected key.")
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(503, "Unable to verify access with Groq. Retry shortly.") from None


@router.put("/models")
def configure(request: Request, payload: object = Body(default=None)):
    workspace = admin(request)
    if not isinstance(payload, dict):
        raise HTTPException(422, "Provide model settings.")
    accounts.limit(request, "model-settings", 12, 60, subject=workspace)
    with store.db() as connection:
        _, encrypted, suffix, revision, _ = read(connection, workspace)
    model = payload.get("model")
    key = payload.get("key", "")
    action = payload.get("action")
    if payload.get("revision") != revision:
        raise HTTPException(409, "Settings changed. Refresh before continuing.")
    if action == "reset":
        model, encrypted, suffix = intelligence.MODEL, "", ""
    elif action in ("check", "save") and model in MODELS and isinstance(key, str):
        if key:
            if not re.fullmatch(r"gsk_[a-zA-Z0-9_-]{20,200}", key):
                raise HTTPException(422, "Enter a valid Groq key.")
            encrypted, suffix = cipher(workspace).encrypt(key.encode()).decode(), key[-4:]
        verify(model, token(workspace, encrypted))
        if action == "check":
            return {"verified": True}
    else:
        raise HTTPException(422, "Select a supported Groq model.")
    with store.db() as connection:
        if revision:
            changed = connection.execute(store.sql("""UPDATE workspace_ai SET model=?, encrypted=?, suffix=?,
                updated=?, revision=revision+1 WHERE workspace_id=? AND revision=?"""),
                (model, encrypted, suffix, int(time.time()), workspace, revision)).rowcount
        else:
            changed = connection.execute(store.sql("""INSERT INTO workspace_ai
                (model, encrypted, suffix, updated, workspace_id, revision) VALUES (?,?,?,?,?,1)
                ON CONFLICT DO NOTHING"""), (model, encrypted, suffix, int(time.time()), workspace)).rowcount
        if not changed:
            raise HTTPException(409, "Settings changed. Refresh before continuing.")
    return settings(request)
