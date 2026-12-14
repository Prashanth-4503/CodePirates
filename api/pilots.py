"""Public expressions of interest. Requests never grant access or send mail."""
import re
import secrets
import time
import unicodedata
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import accounts, operations, store


router = APIRouter(prefix="/v1")
Status = Literal["new", "contacted", "closed"]
PAGE_SIZE = 20


class Pilot(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    organization: str = Field(min_length=2, max_length=100)
    email: str = Field(max_length=254)
    audience: Literal["training", "hiring", "education"]
    size_band: Literal["1–25", "26–100", "101–500", "501+"]

    @field_validator("organization")
    @classmethod
    def valid_name(cls, value):
        if not any(c.isalnum() for c in value) or any(unicodedata.category(c).startswith("C") for c in value):
            raise ValueError("Enter an organization name.")
        return " ".join(value.split())

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        email = accounts.normalized_email(value)
        local, domain = email.split("@")
        if (not re.fullmatch(r"[a-z0-9_+.'%!-]{1,64}", local) or ".." in local or local.strip(".") != local
                or not re.fullmatch(r"[a-z]{2,63}", domain.split(".")[-1])
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in domain.split("."))):
            raise ValueError("Enter a valid work email.")
        return email


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status
    version: int = Field(ge=1, le=2147483646, strict=True)


@router.post("/pilots", status_code=202)
def create_pilot(payload: Pilot, request: Request):
    accounts.limit(request, "pilot", 8, seconds=600)
    accounts.limit(request, "pilot-email", 3, seconds=600, subject=payload.email)
    now = int(time.time())
    # Replays have the same response as new requests. Never overwrite an
    # operator's work or reveal whether this email has already been submitted.
    key = accounts.digest(f"{now // 86400}:{payload.email}:{payload.organization.casefold()}:{payload.audience}:{payload.size_band}")
    with store.db() as connection:
        connection.execute(store.sql("""
            INSERT INTO pilot_requests (id, request_key, organization, email, audience, size_band, status, created)
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?) ON CONFLICT (request_key) DO NOTHING
        """), (secrets.token_hex(16), key, payload.organization, payload.email, payload.audience, payload.size_band, now))
    return {"received": True}


@router.get("/operations/pilots")
def list_pilots(request: Request, response: Response, status: Status = "new", offset: int = Query(0, ge=0, le=1000000)):
    operations.require_operator(request)
    response.headers["Cache-Control"] = "private, no-store"
    with store.db() as connection:
        rows = connection.execute(store.sql("""
            SELECT id, organization, email, audience, size_band, created, version
            FROM pilot_requests WHERE status = ? ORDER BY created DESC, id DESC LIMIT ? OFFSET ?
        """), (status, PAGE_SIZE + 1, offset)).fetchall()
    return {"items": [dict(id=row[0], organization=row[1], email=row[2], audience=row[3],
                           size_band=row[4], created=row[5], version=row[6]) for row in rows[:PAGE_SIZE]],
            "more": len(rows) > PAGE_SIZE}


@router.put("/operations/pilots/{pilot_id}")
def update_pilot(pilot_id: str, payload: Update, request: Request):
    operations.require_operator(request)
    with store.db() as connection:
        row = connection.execute(store.sql("""
            UPDATE pilot_requests SET status = ?, version = version + 1
            WHERE id = ? AND version = ? RETURNING id
        """), (payload.status, pilot_id, payload.version)).fetchone()
        if not row:
            raise HTTPException(409, "This request has changed. Refresh the list and try again.")
    return {"status": payload.status}
