import hashlib
import hmac
import os
import re
import secrets
import time
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pwdlib import PasswordHash
from pydantic import BaseModel, Field, field_validator

from . import capacity, notifications, staff
from .store import db, sql

router = APIRouter(prefix="/v1")
KEY = "proofloop_account"
SESSION_SECONDS = 14 * 86400
VERIFY_SECONDS = 86400
PASSWORDS = PasswordHash.recommended()
DUMMY_PASSWORD = PASSWORDS.hash(secrets.token_urlsafe())
AdminKey = Annotated[str | None, Header(alias="X-Workspace-Key")]


def retired_email(email):
    return email.endswith(("@accounts.proofloop.test", "@demo.proofloop.test"))


def normalized_email(value):
    email = value.strip().casefold()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Enter a valid email address.")
    return email


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def client_ip(request):
    # Only the web proxy may name the client. Without its token, a caller could rotate the
    # header to dodge network limits or spend another person's per-client allowance.
    token = os.getenv("PROOFLOOP_PROXY_TOKEN", "")
    forwarded = request.headers.get("X-ProofLoop-Client")
    if forwarded and token and hmac.compare_digest(token.encode(), request.headers.get("X-ProofLoop-Proxy", "").encode()):
        return forwarded
    return request.client.host if request.client else "unknown"


def limit(request, label, maximum, seconds=300, *, subject=None, per_client=False):
    ip = client_ip(request)
    key = digest(f"{label}:{ip}" if subject is None else
                 f"identity:{label}:{subject}" + (f":{ip}" if per_client else ""))
    now = int(time.time())
    with db() as connection:
        hits = connection.execute(sql("""
            INSERT INTO request_limits (id, until, hits) VALUES (?, ?, 1)
            ON CONFLICT (id) DO UPDATE SET
                hits = CASE WHEN request_limits.until <= ? THEN 1 ELSE request_limits.hits + 1 END,
                until = CASE WHEN request_limits.until <= ? THEN excluded.until ELSE request_limits.until END
            RETURNING hits
        """), (key, now + seconds, now, now)).fetchone()[0]
        if secrets.randbelow(128) == 0:
            connection.execute(sql("DELETE FROM request_limits WHERE until <= ?"), (now,))
    if hits > maximum:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.", headers={"Retry-After": str(seconds)})


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)
    invitation: str = Field(default="", max_length=100)
    email_format = field_validator("email")(normalized_email)


class Signup(Login):
    password: str = Field(min_length=12, max_length=128)
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value):
        if not value.strip():
            raise ValueError("Enter your name.")
        return value.strip()


class Invitation(BaseModel):
    email: str = Field(max_length=254)
    email_format = field_validator("email")(normalized_email)


class EmailToken(BaseModel):
    token: str = Field(min_length=43, max_length=43)


class PasswordReset(EmailToken):
    password: str = Field(min_length=12, max_length=128)

class AvatarPreference(BaseModel):
    avatar: Literal["round-glasses", "beanie", "curly", "headphones", "fringe", "ponytail", "wavy", "star-glasses"] | None


class WorkspaceName(BaseModel):
    name: str = Field(min_length=1, max_length=100)


def user_view(row):
    user = dict(zip(("id", "name", "email", "role", "workspace_id", "workspace", "avatar", "demo", "google_connected",
                     "email_verified"), row))
    user["demo"] = bool(user.get("demo"))
    user["email_verified"] = bool(user.get("email_verified"))
    return user


VERIFIED = "NOT EXISTS (SELECT 1 FROM unverified_emails v WHERE v.user_id = u.id)"


def current(request):
    token = request.cookies.get(KEY, "")
    if not token or len(token) > 100:
        return None
    with db() as connection:
        row = connection.execute(sql(f"""
            SELECT u.id, u.name, u.email, {staff.ACCOUNT_ROLE}, w.id, w.name, p.avatar, d.id,
                   EXISTS (SELECT 1 FROM google_identities g WHERE g.user_id = u.id), {VERIFIED}
            FROM account_sessions s JOIN users u ON u.id = s.user_id
            JOIN workspaces w ON w.id = u.workspace_id
            LEFT JOIN account_profiles p ON p.user_id = u.id
            LEFT JOIN demo_workspaces d ON d.id = w.id
            {staff.GRANT_JOIN}
            WHERE s.token = ? AND s.expires > ? AND d.id IS NULL
        """), (digest(token), int(time.time()))).fetchone()
    return user_view(row) if row else None


def google_available():
    return bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET"))


def account_settings(user):
    return {**user, "google_connected": bool(user.get("google_connected")), "google_available": google_available(),
            "operator_available": bool(user.get("google_connected") and not user["demo"] and
                                       user["id"] == os.getenv("PROOFLOOP_OPERATOR_ACCOUNT_ID")),
            "email_mode": "disabled" if user["demo"] else notifications.mail_mode()}


def require(request, admin=False):
    user = current(request)
    if not user:
        raise HTTPException(401, "Sign in to your workspace to continue.")
    if admin and user["role"] != "admin":
        raise HTTPException(403, "Only workspace administrators can do this.")
    return user


def require_candidate(request: Request):
    user = require(request)
    if user["role"] != "candidate":
        raise HTTPException(403, "Sign in as a candidate to use this feature.")
    return user


def issue(connection, request, response, user_id):
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    previous = request.cookies.get(KEY)
    if previous:
        connection.execute(sql("DELETE FROM account_sessions WHERE token = ?"), (digest(previous),))
    connection.execute(sql("DELETE FROM account_sessions WHERE expires <= ? AND user_id = ?"), (now, user_id))
    connection.execute(sql("INSERT INTO account_sessions (token, user_id, expires) VALUES (?, ?, ?)"),
                       (digest(token), user_id, now + SESSION_SECONDS))
    set_session_cookie(request, response, KEY, token)


def set_session_cookie(request, response, key, value):
    response.set_cookie(key, value, max_age=SESSION_SECONDS, httponly=True, samesite="lax",
                        secure=bool(os.getenv("PROOFLOOP_PROXY_TOKEN")) or request.url.scheme == "https")


def request_verification(connection, user_id, email, invitation_hash=None):
    now = int(time.time())
    if invitation_hash is None:
        pending = connection.execute(sql("""
            SELECT invitation FROM email_verifications WHERE user_id = ? AND invitation IS NOT NULL AND expires > ?
            ORDER BY expires DESC LIMIT 1
        """), (user_id, now)).fetchone()
        invitation_hash = pending[0] if pending else None
    token = secrets.token_urlsafe(32)
    if not notifications.enqueue(connection, "verify_email", digest(token), email, {"token": token}, expires=now + VERIFY_SECONDS):
        return False
    # Keep a few recent links valid so a resend never invalidates the email already being opened.
    connection.execute(sql("""
        DELETE FROM email_verifications WHERE expires <= ? OR user_id = ? AND token NOT IN (
            SELECT token FROM email_verifications WHERE user_id = ? ORDER BY expires DESC LIMIT 2)
    """), (now, user_id, user_id))
    connection.execute(sql("INSERT INTO email_verifications (token, user_id, expires, invitation) VALUES (?, ?, ?, ?)"),
                       (digest(token), user_id, now + VERIFY_SECONDS, invitation_hash))
    return True


def create_account(connection, email, name, invitation_hash, password_hash, verified=True):
    if retired_email(email):
        raise HTTPException(409, "Use your own email address.")
    user_id = uuid.uuid4().hex
    if invitation_hash and verified:
        workspace_id, workspace, role, is_demo = staff.claim(connection, invitation_hash, email)
    else:
        # An unverified address cannot claim staff access. The invitation waits on the verification link.
        if invitation_hash and not staff.pending(connection, invitation_hash, email, int(time.time())):
            raise staff.invitation_error()
        workspace_id = uuid.uuid4().hex
        workspace = "Personal practice"
        connection.execute(sql("INSERT INTO workspaces (id, name) VALUES (?, ?)"), (workspace_id, workspace))
        role, is_demo = "candidate", False
    inserted = connection.execute(sql("""
        INSERT INTO users (id, workspace_id, role, email, name, password_hash)
        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (email) DO NOTHING
    """), (user_id, workspace_id, role, email, name, password_hash)).rowcount
    if not inserted:
        raise HTTPException(409, "This email already has an account. Sign in to continue.")
    if invitation_hash and verified:
        staff.grant(connection, user_id, staff.Membership(workspace_id, workspace, role, is_demo))
    if not verified:
        connection.execute(sql("INSERT INTO unverified_emails (user_id) VALUES (?)"), (user_id,))
        request_verification(connection, user_id, email, invitation_hash)
    elif not is_demo:
        # Never echo typed text: anyone can register any address, so this mail must not carry their words.
        notifications.enqueue(connection, "welcome", user_id, email, {})
    return user_view((user_id, name, email, role, workspace_id, workspace, None, is_demo, False, verified))


def accept_staff_invitation(connection, user_id, email, signature):
    membership = staff.claim(connection, signature, email)
    # Serialize concurrent invitations for the same account before changing its role.
    connection.execute(sql("UPDATE users SET name = name WHERE id = ? AND email = ?"), (user_id, email))
    row = connection.execute(sql(f"""
        SELECT u.id, u.name, u.email, {staff.ACCOUNT_ROLE}, w.id, w.name, p.avatar, d.id, {VERIFIED}
        FROM users u JOIN workspaces w ON w.id = u.workspace_id
        LEFT JOIN account_profiles p ON p.user_id = u.id LEFT JOIN demo_workspaces d ON d.id = w.id
        {staff.GRANT_JOIN}
        WHERE u.id = ? AND u.email = ?
    """), (user_id, email)).fetchone()
    if not row or row[7] or membership.demo or not row[8]:
        raise staff.invitation_error()
    _, name, _, role, workspace_id, _, avatar, _, _ = row
    same_workspace_upgrade = role == "evaluator" and membership.role == "admin" and workspace_id == membership.workspace_id
    if role != "candidate" and not same_workspace_upgrade:
        raise HTTPException(400, "This account already has staff access. Ask your organization to review your invitation.")

    connection.execute(sql("UPDATE users SET workspace_id = ?, role = ? WHERE id = ?"),
                       (membership.workspace_id, membership.role, user_id))
    staff.grant(connection, user_id, membership)
    connection.execute(sql("DELETE FROM account_sessions WHERE user_id = ?"), (user_id,))
    connection.execute(sql("DELETE FROM password_resets WHERE user_id = ?"), (user_id,))
    return user_view((user_id, name, email, membership.role, membership.workspace_id, membership.workspace, avatar, False,
                      None, True))


@router.post("/account/signup", status_code=201)
async def signup(payload: Signup, request: Request, response: Response):
    return await capacity.passwords.call(_signup, payload, request, response)


def _signup(payload: Signup, request: Request, response: Response):
    limit(request, "signup", 240)
    limit(request, "signup", 8, subject=payload.email, per_client=True)
    password_hash = PASSWORDS.hash(payload.password)
    with db() as connection:
        # Without outbound mail there is no way to prove an address, so local installs trust it.
        user = create_account(connection, payload.email, payload.name,
                              digest(payload.invitation) if payload.invitation else None, password_hash,
                              verified=notifications.mail_mode() == "disabled")
        issue(connection, request, response, user["id"])
    return {**user, "invitation_pending": bool(payload.invitation) and not user["email_verified"]}


@router.post("/account/login")
async def login(payload: Login, request: Request, response: Response):
    return await capacity.passwords.call(_login, payload, request, response)


def _login(payload: Login, request: Request, response: Response):
    limit(request, "login", 240)
    # Count failures per address and network so guesses from elsewhere cannot lock the owner out.
    limit(request, "login", 20, subject=payload.email, per_client=True)
    limit(request, "login-ceiling", 200, subject=payload.email)
    if retired_email(payload.email):
        raise HTTPException(401, "Email or password is incorrect.")
    with db() as connection:
        row = connection.execute(sql(f"""
            SELECT u.id, u.name, u.email, {staff.ACCOUNT_ROLE}, w.id, w.name, p.avatar, d.id,
                   EXISTS (SELECT 1 FROM google_identities g WHERE g.user_id = u.id), {VERIFIED}, u.password_hash
            FROM users u JOIN workspaces w ON w.id = u.workspace_id
            LEFT JOIN account_profiles p ON p.user_id = u.id LEFT JOIN demo_workspaces d ON d.id = w.id
            {staff.GRANT_JOIN}
            WHERE u.email = ?
        """), (payload.email,)).fetchone()
    valid = PASSWORDS.verify(payload.password, row[-1] if row and row[-1] else DUMMY_PASSWORD)
    if not row or row[7] or not row[-1] or not valid:
        raise HTTPException(401, "Email or password is incorrect.")
    user = user_view(row[:-1])
    with db() as connection:
        # Confirmation or reset may have replaced the password during verification.
        unchanged = connection.execute(sql(
            "UPDATE users SET name = name WHERE id = ? AND password_hash = ?"
        ), (row[0], row[-1])).rowcount
        if not unchanged:
            raise HTTPException(401, "Email or password is incorrect.")
        pending = False
        if payload.invitation and user["email_verified"]:
            user = accept_staff_invitation(connection, row[0], payload.email, digest(payload.invitation))
        elif payload.invitation:
            signature = digest(payload.invitation)
            if not staff.pending(connection, signature, payload.email, int(time.time())):
                raise staff.invitation_error()
            pending = request_verification(connection, row[0], payload.email, signature)
        issue(connection, request, response, row[0])
    return {**user, "invitation_pending": pending}


@router.post("/account/verify")
async def verify_email(payload: PasswordReset, request: Request, response: Response):
    return await capacity.passwords.call(_verify_email, payload, request, response)


def _verify_email(payload: PasswordReset, request: Request, response: Response):
    limit(request, "verify-email", 150)
    limit(request, "verify-email", 5, subject=payload.token)
    password_hash = PASSWORDS.hash(payload.password)
    signature, now = digest(payload.token), int(time.time())
    with db() as connection:
        account = connection.execute(sql("""
            UPDATE users SET password_hash = ? WHERE id = (
                SELECT user_id FROM email_verifications WHERE token = ? AND expires > ?
            ) AND EXISTS (SELECT 1 FROM unverified_emails WHERE user_id = users.id)
            RETURNING email
        """), (password_hash, signature, now)).fetchone()
        if not account:
            raise HTTPException(400, "This verification link has expired or was already used.")
        row = connection.execute(sql("""
            DELETE FROM email_verifications WHERE token = ? AND expires > ? RETURNING user_id, invitation
        """), (signature, now)).fetchone()
        if not row:
            raise HTTPException(400, "This verification link has expired or was already used.")
        user_id, invitation = row
        if not invitation:
            # Any of the account's recent links confirms the address, so keep an invitation sent with another one.
            pending = connection.execute(sql("""
                SELECT invitation FROM email_verifications WHERE user_id = ? AND invitation IS NOT NULL AND expires > ?
                ORDER BY expires DESC LIMIT 1
            """), (user_id, int(time.time()))).fetchone()
            invitation = pending and pending[0]
        email = account[0]
        connection.execute(sql("DELETE FROM account_sessions WHERE user_id = ?"), (user_id,))
        connection.execute(sql("DELETE FROM password_resets WHERE user_id = ?"), (user_id,))
        connection.execute(sql("DELETE FROM unverified_emails WHERE user_id = ?"), (user_id,))
        connection.execute(sql("DELETE FROM email_verifications WHERE user_id = ?"), (user_id,))
    accepted = None
    if invitation:
        # Separate transaction: an expired invitation must not undo the verification.
        try:
            with db() as connection:
                accept_staff_invitation(connection, user_id, email, invitation)
            accepted = True
        except HTTPException:
            accepted = False
    # The link proves control of the inbox, like a password reset link.
    with db() as connection:
        issue(connection, request, response, user_id)
    return {"verified": True, "invitation_accepted": accepted}


@router.post("/account/verify/resend", status_code=202)
def resend_verification(request: Request):
    user = require(request)
    limit(request, "verify-resend", 30)
    limit(request, "verify-resend", 3, seconds=900, subject=user["id"])
    if user["email_verified"] or user["demo"]:
        return {"queued": False}
    with db() as connection:
        if notifications.mail_mode() == "disabled":
            raise HTTPException(503, "Verification email is temporarily unavailable.")
        pending = connection.execute(sql("""
            UPDATE users SET name = name WHERE id = ?
            AND EXISTS (SELECT 1 FROM unverified_emails WHERE user_id = users.id)
        """), (user["id"],)).rowcount
        if not pending:
            return {"queued": False}
        return {"queued": request_verification(connection, user["id"], user["email"])}


@router.get("/account")
def profile(request: Request):
    return account_settings(require(request))


@router.post("/account/password/forgot", status_code=202)
def forgot_password(payload: Invitation, request: Request):
    limit(request, "forgot-password", 150)
    limit(request, "forgot-password", 5, subject=payload.email, per_client=True)
    limit(request, "forgot-password-ceiling", 20, subject=payload.email)
    if notifications.mail_mode() == "disabled":
        raise HTTPException(503, "Password reset email is unavailable.")
    now = int(time.time())
    with db() as connection:
        row = connection.execute(sql("""
            SELECT u.id FROM users u LEFT JOIN demo_workspaces d ON d.id = u.workspace_id
            WHERE u.email = ? AND d.id IS NULL
        """), (payload.email,)).fetchone()
        if row:
            token = secrets.token_urlsafe(32)
            if notifications.enqueue(connection, "password_reset", digest(token), payload.email,
                                     {"token": token}, expires=now + 1800):
                # Keep the latest links valid so someone else's request cannot cancel a reset in progress.
                connection.execute(sql("""
                    DELETE FROM password_resets WHERE expires <= ? OR user_id = ? AND token NOT IN (
                        SELECT token FROM password_resets WHERE user_id = ? ORDER BY expires DESC LIMIT 2)
                """), (now, row[0], row[0]))
                connection.execute(sql("INSERT INTO password_resets (token, user_id, expires) VALUES (?, ?, ?)"),
                                   (digest(token), row[0], now + 1800))
    return {"ok": True}


@router.post("/account/password/reset")
async def reset_password(payload: PasswordReset, request: Request, response: Response):
    return await capacity.passwords.call(_reset_password, payload, request, response)


def _reset_password(payload, request, response):
    limit(request, "reset-password", 150)
    limit(request, "reset-password", 5, subject=payload.token)
    password_hash = PASSWORDS.hash(payload.password)
    signature, now = digest(payload.token), int(time.time())
    with db() as connection:
        row = connection.execute(sql("""
            UPDATE users SET name = name WHERE id = (
                SELECT user_id FROM password_resets WHERE token = ? AND expires > ?
            )
            RETURNING id
        """), (signature, now)).fetchone()
        if not row or not connection.execute(sql(
            "DELETE FROM password_resets WHERE token = ? AND expires > ? RETURNING user_id"
        ), (signature, now)).fetchone():
            raise HTTPException(400, "This reset link has expired or was already used.")
        connection.execute(sql("UPDATE users SET password_hash = ? WHERE id = ?"), (password_hash, row[0]))
        connection.execute(sql("DELETE FROM account_sessions WHERE user_id = ?"), (row[0],))
        connection.execute(sql("DELETE FROM password_resets WHERE user_id = ?"), (row[0],))
        # The reset link proved control of the inbox.
        connection.execute(sql("DELETE FROM unverified_emails WHERE user_id = ?"), (row[0],))
        connection.execute(sql("DELETE FROM email_verifications WHERE user_id = ?"), (row[0],))
        issue(connection, request, response, row[0])
    return {"ok": True}


@router.put("/account/avatar")
def set_avatar(payload: AvatarPreference, request: Request):
    user = require(request)
    with db() as connection:
        if payload.avatar is None:
            connection.execute(sql("DELETE FROM account_profiles WHERE user_id = ?"), (user["id"],))
        else:
            connection.execute(sql("""
                INSERT INTO account_profiles (user_id, avatar) VALUES (?, ?)
                ON CONFLICT (user_id) DO UPDATE SET avatar = excluded.avatar
            """), (user["id"], payload.avatar))
    return account_settings({**user, "avatar": payload.avatar})


@router.post("/account/logout", status_code=204)
def logout(request: Request, response: Response):
    token = request.cookies.get(KEY)
    if token:
        with db() as connection:
            connection.execute(sql("DELETE FROM account_sessions WHERE token = ?"), (digest(token),))
    response.delete_cookie(KEY, secure=bool(os.getenv("PROOFLOOP_PROXY_TOKEN")) or request.url.scheme == "https",
                           httponly=True, samesite="lax")


@router.get("/team")
def team(request: Request):
    owner = require(request, admin=True)
    with db() as connection:
        return [
            {"id": user_id, "name": name, "email": email,
             "role": role, "removable": bool(granted) and role == "evaluator"}
            for user_id, name, email, role, granted in connection.execute(sql(f"""
                SELECT u.id, u.name, u.email, {staff.ACCOUNT_ROLE} AS role, g.user_id
                FROM users u LEFT JOIN demo_workspaces d ON d.id = u.workspace_id
                {staff.GRANT_JOIN}
                WHERE u.workspace_id = ? AND ({staff.ACCOUNT_ROLE}) IN ('admin', 'evaluator')
                ORDER BY role, u.name
            """), (owner["workspace_id"],))
        ]


@router.put("/team/workspace")
def rename_workspace(payload: WorkspaceName, request: Request):
    owner = require(request, admin=True)
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Enter a workspace name.")
    with db() as connection:
        connection.execute(sql("UPDATE workspaces SET name = ? WHERE id = ?"), (name, owner["workspace_id"]))
    return account_settings({**owner, "workspace": name})


@router.post("/team/invitations", status_code=201)
def invite(payload: Invitation, request: Request):
    owner = require(request, admin=True)
    if retired_email(payload.email):
        raise HTTPException(409, "Use a team member’s own email address for an invitation.")
    limit(request, "team-" + owner["workspace_id"], 30)
    with db() as connection:
        existing = connection.execute(sql(f"""
            SELECT {staff.ACCOUNT_ROLE}, d.id FROM users u LEFT JOIN demo_workspaces d ON d.id = u.workspace_id
            {staff.GRANT_JOIN} WHERE u.email = ?
        """), (payload.email,)).fetchone()
        if existing and (owner["demo"] or existing[0] != "candidate" or existing[1]):
            raise HTTPException(409, "This account cannot be added as an evaluator.")
        token, signature, expires = staff.mint(connection, owner["workspace_id"], payload.email, "evaluator", owner["id"], 7 * 86400)
        queued = False
        if not owner["demo"]:
            queued = notifications.enqueue(connection, "team_invite", signature, payload.email, {
                "name": owner["name"], "workspace": owner["workspace"], "token": token, "expires": expires,
            }, expires=expires)
    return {"token": token, "expires": expires, "email_queued": queued}


@router.get("/team/invitations")
def pending_invitations(request: Request):
    owner = require(request, admin=True)
    with db() as connection:
        rows = connection.execute(sql(f"""
            SELECT DISTINCT email FROM staff_invitations WHERE workspace_id = ? AND role = 'evaluator'
              AND claimed = 0 AND expires > ? AND {staff.ACTIVE_ISSUER} ORDER BY email
        """), (owner["workspace_id"], int(time.time())))
        return [row[0] for row in rows]


@router.post("/team/invitations/cancel", status_code=204)
def cancel_invitation(payload: Invitation, request: Request):
    owner = require(request, admin=True)
    with db() as connection:
        connection.execute(sql("""
            DELETE FROM staff_invitations WHERE workspace_id = ? AND email = ?
              AND role = 'evaluator' AND claimed = 0
        """), (owner["workspace_id"], payload.email))


@router.delete("/team/members/{member_id}", status_code=204)
def remove_evaluator(member_id: str, request: Request):
    owner = require(request, admin=True)
    with db() as connection:
        member = connection.execute(sql("""
            UPDATE users SET name = name WHERE id = ? AND workspace_id = ? RETURNING id
        """), (member_id, owner["workspace_id"])).fetchone()
        removed = member and connection.execute(sql("""
            DELETE FROM staff_grants WHERE user_id = ? AND workspace_id = ? AND role = 'evaluator' RETURNING user_id
        """), (member_id, owner["workspace_id"])).fetchone()
        if not removed:
            raise HTTPException(404, "Evaluator was not found in this workspace.")
        workspace = owner["workspace_id"]
        if not owner["demo"]:
            workspace = uuid.uuid4().hex
            connection.execute(sql("INSERT INTO workspaces (id, name) VALUES (?, 'Personal practice')"), (workspace,))
        connection.execute(sql("UPDATE users SET workspace_id = ?, role = 'candidate' WHERE id = ?"),
                           (workspace, member_id))
        connection.execute(sql("DELETE FROM account_sessions WHERE user_id = ?"), (member_id,))
