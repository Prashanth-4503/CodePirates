"""Google authorization-code flow backed by the existing ProofLoop account cookie."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from functools import partial
from typing import Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import accounts, capacity, notifications, operations, staff, store

router = APIRouter(prefix="/v1")
FLOW_COOKIE = "proofloop_google_flow"
CALLBACK = "/api/auth/callback/google"
FLOW_TTL = 600
AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class StartGoogle(BaseModel):
    mode: Literal["sign-in", "sign-up", "link", "operator"]
    invitation: str = Field(default="", max_length=100)
    next: str = Field(default="", max_length=128)


def return_path(value):
    if value == "/join":
        return value
    if isinstance(value, str) and re.fullmatch(
        r"/workspace(?:\?view=(?:assessments|candidate|challenges|training|scorecards|drives|team|profile)(?:&drive=[a-f0-9]{32})?)?"
        r"|/practice\?account=1&id=[a-f0-9]{32}"
        r"|/labs(?:/[a-z0-9]+(?:-[a-z0-9]+)*)?|/games(?:\?room=[2-9A-HJ-NP-Z]{6})?", value
    ):
        return value
    return "/workspace"


def is_secure(request):
    return bool(os.getenv("PROOFLOOP_PROXY_TOKEN")) or request.url.scheme == "https" or notifications.app_origin().startswith("https://")


@router.post("/account/google/start")
def start(payload: StartGoogle, request: Request, response: Response):
    if not accounts.google_available():
        raise HTTPException(503, "Google sign-in is unavailable.")
    accounts.limit(request, "google-start", 240)
    browser = request.cookies.get("proofloop_oauth_browser", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", browser):
        browser = secrets.token_urlsafe(32)
        response.set_cookie("proofloop_oauth_browser", browser, max_age=FLOW_TTL, httponly=True,
                            secure=is_secure(request), samesite="lax", path="/api/v1/account/google")
    accounts.limit(request, "google-start", 20, subject=browser)
    user_id = None
    if payload.mode == "link":
        user = accounts.require(request)
        if user["demo"]:
            raise HTTPException(403, "Use your own workspace to connect Google.")
        if not user["email_verified"]:
            raise HTTPException(403, "Confirm your email address before connecting Google.")
        user_id = user["id"]
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    origin = notifications.app_origin()
    now = int(time.time())
    flow = {
        "mode": payload.mode, "nonce": nonce, "verifier": verifier,
        "invitation_hash": accounts.digest(payload.invitation) if payload.mode != "link" and payload.invitation else None,
        "user_id": user_id,
        "next": return_path(payload.next),
    }
    with store.db() as connection:
        connection.execute(store.sql("DELETE FROM google_flows WHERE expires <= ?"), (now,))
        connection.execute(store.sql("INSERT INTO google_flows (state, data, expires) VALUES (?, ?, ?)"),
                           (accounts.digest(state), json.dumps(flow), now + FLOW_TTL))
    response.set_cookie(FLOW_COOKIE, state, max_age=FLOW_TTL, path=CALLBACK, httponly=True,
                        secure=is_secure(request), samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    query = urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "redirect_uri": origin + CALLBACK,
        "response_type": "code", "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    })
    return {"url": AUTHORIZATION_URL + "?" + query}


def take_flow(request, state):
    cookie = request.cookies.get(FLOW_COOKIE, "")
    if len(state) != 43 or not state.isascii() or not cookie.isascii() or not hmac.compare_digest(state, cookie):
        return None
    with store.db() as connection:
        row = connection.execute(store.sql("""
            DELETE FROM google_flows WHERE state = ? AND expires > ? RETURNING data
        """), (accounts.digest(state), int(time.time()))).fetchone()
    return json.loads(row[0]) if row else None


def verify(code, flow):
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2 import id_token
    from google.auth.exceptions import GoogleAuthError
    import requests

    try:
        response = httpx.post(TOKEN_URL, data={
            "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "code": code, "code_verifier": flow["verifier"], "grant_type": "authorization_code",
            "redirect_uri": notifications.app_origin() + CALLBACK,
        }, timeout=10)
        response.raise_for_status()
        with requests.Session() as session:
            claims = id_token.verify_oauth2_token(
                response.json()["id_token"], partial(GoogleRequest(session), timeout=8), os.environ["GOOGLE_CLIENT_ID"],
                clock_skew_in_seconds=15,
            )
        email = accounts.normalized_email(claims["email"])
        subject = claims["sub"]
        if (claims.get("nonce") != flow["nonce"] or claims.get("email_verified") is not True
                or not isinstance(subject, str) or not 1 <= len(subject) <= 255
                or claims.get("azp", os.environ["GOOGLE_CLIENT_ID"]) != os.environ["GOOGLE_CLIENT_ID"]):
            return None
        name = str(claims.get("name") or email.split("@")[0]).strip()[:80]
        return subject, email, name or "ProofLoop user"
    except (httpx.HTTPError, GoogleAuthError, requests.RequestException, ValueError, KeyError, TypeError):
        return None


def redirect(request, location):
    response = RedirectResponse(location, status_code=303, headers={"Cache-Control": "no-store"})
    response.delete_cookie(FLOW_COOKIE, path=CALLBACK, secure=is_secure(request), httponly=True, samesite="lax")
    return response


def failure(request, flow, code):
    destination = {"sign-in": "/sign-in", "sign-up": "/sign-up", "link": "/workspace", "operator": "/operations"}.get(
        flow["mode"] if flow else "sign-in", "/sign-in")
    query = {"google": code}
    if destination != "/workspace" and flow and return_path(flow.get("next")) != "/workspace":
        query["next"] = return_path(flow.get("next"))
    return redirect(request, destination + "?" + urlencode(query) + ("#profile" if destination == "/workspace" else ""))


@router.get("/auth/callback/google")
async def callback(request: Request, state: str = "", code: str = "", error: str = ""):
    return await capacity.oauth.call(_callback, request, state, code, error)


def _callback(request, state, code, error):
    flow = take_flow(request, state)
    if not flow or error or not code or len(code) > 2048 or not accounts.google_available():
        return failure(request, flow, "cancelled")
    identity = verify(code, flow)
    if not identity:
        return failure(request, flow, "unverified")
    subject, email, name = identity
    link_user = accounts.current(request) if flow["mode"] == "link" else None
    try:
        with store.db() as connection:
            linked = connection.execute(store.sql("SELECT user_id FROM google_identities WHERE subject = ?"), (subject,)).fetchone()
            if accounts.retired_email(email) or (linked and not connection.execute(store.sql("""
                SELECT 1 FROM users WHERE id = ? AND email = ?
                AND workspace_id NOT IN (SELECT id FROM demo_workspaces)
            """), (linked[0], email)).fetchone()):
                return failure(request, flow, "unverified")
            if flow["mode"] == "operator":
                response = redirect(request, "/operations")
                if not linked or not operations.issue_session(connection, request, response, linked[0], email):
                    return failure(request, flow, "operator_denied")
                return response
            if flow["mode"] == "link":
                if not link_user or link_user["id"] != flow["user_id"] or link_user["email"] != email or link_user["demo"]:
                    return failure(request, flow, "link_mismatch")
                if not link_user["email_verified"]:
                    return failure(request, flow, "verify_required")
                if linked and linked[0] != link_user["id"]:
                    return failure(request, flow, "already_linked")
                user_id = link_user["id"]
            elif linked:
                user_id = linked[0]
                if flow["invitation_hash"]:
                    signature = flow["invitation_hash"]
                    staff.prepare_initial_admin_invitation(connection, signature, user_id, email)
                    accounts.accept_staff_invitation(connection, user_id, email, signature)
            else:
                exists = connection.execute(store.sql("SELECT 1 FROM users WHERE email = ?"), (email,)).fetchone()
                if exists:
                    return failure(request, flow, "existing_account")
                if flow["mode"] == "sign-in":
                    return failure(request, flow, "signup_required")
                user = accounts.create_account(connection, email, name, flow["invitation_hash"], "")
                user_id = user["id"]
            if not linked:
                inserted = connection.execute(store.sql("""
                    INSERT INTO google_identities (subject, user_id) VALUES (?, ?) ON CONFLICT DO NOTHING
                """), (subject, user_id)).rowcount
                if not inserted:
                    raise HTTPException(409, "Google account is already connected.")
            response = redirect(request, "/workspace?google=connected#profile" if link_user else return_path(flow.get("next")))
            accounts.issue(connection, request, response, user_id)
    except HTTPException as error:
        return failure(request, flow, "bad_invite" if error.status_code == 400 else "already_linked")
    return response
