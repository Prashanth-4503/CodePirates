"""ProofLoop operator access and client provisioning."""
import os
import secrets
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import accounts, cache, intelligence, circuit_management, notifications, operations_metrics, staff, store
from .challenge_authoring import Challenge, ChallengeBrief, generate_challenge, prepare_challenge, verify_challenge

router = APIRouter(prefix="/v1/operations")
COOKIE = "proofloop_operations"
SESSION_SECONDS = 3600


def issue_session(connection, request, response, linked_user_id, email):
    approved = os.getenv("PROOFLOOP_OPERATOR_ACCOUNT_ID")
    if not approved or linked_user_id != approved:
        return False
    match = connection.execute(store.sql("""
        SELECT 1 FROM users u LEFT JOIN demo_workspaces d ON d.id = u.workspace_id
        WHERE u.id = ? AND u.email = ? AND d.id IS NULL
    """), (linked_user_id, email)).fetchone()
    if not match:
        return False

    now = int(time.time())
    token = secrets.token_urlsafe(32)
    old = request.cookies.get(COOKIE, "")
    connection.execute(store.sql("DELETE FROM operator_sessions WHERE expires <= ? OR token = ?"),
                       (now, accounts.digest(old)))
    connection.execute(store.sql("INSERT INTO operator_sessions (token, user_id, expires) VALUES (?, ?, ?)"),
                       (accounts.digest(token), approved, now + SESSION_SECONDS))
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict",
                        path="/api/v1/operations", secure=request.url.scheme == "https" or
                        bool(os.getenv("PROOFLOOP_PROXY_TOKEN")))
    return True


def require_operator(request):
    token = request.cookies.get(COOKIE, "")
    approved = os.getenv("PROOFLOOP_OPERATOR_ACCOUNT_ID")
    if approved and len(token) == 43:
        with store.db() as connection:
            row = connection.execute(store.sql("""
                SELECT 1 FROM operator_sessions WHERE token = ? AND user_id = ? AND expires > ?
            """), (accounts.digest(token), approved, int(time.time()))).fetchone()
        if row:
            return approved
    raise HTTPException(401, "Sign in with a ProofLoop operator account.")


class ClientSetup(accounts.Invitation):
    name: str = Field(min_length=1, max_length=100)


@router.get("/challenges")
def global_challenges(request: Request):
    require_operator(request)
    return store.collection("challenges")


@router.post("/challenges/generate")
def draft_global_challenge(payload: ChallengeBrief, request: Request):
    user = require_operator(request)
    accounts.limit(request, "challenge-generation:" + user, 8)
    return generate_challenge(payload)


@router.post("/challenges/validate")
def verify_global_challenge(payload: Challenge, request: Request):
    user = require_operator(request)
    accounts.limit(request, "challenge-validation:" + user, 20)
    return verify_challenge(payload.model_dump())


@router.put("/challenges/{slug}")
def save_global_challenge(slug: str, payload: Challenge, request: Request):
    require_operator(request)
    accounts.limit(request, "operator-challenge", 30)
    record = prepare_challenge(slug, payload, store.get("challenges", slug))
    store.write_challenge(record)
    return record


@router.get("/circuit")
def circuit(request: Request):
    require_operator(request)
    with store.db() as connection:
        record = circuit_management.read_settings(connection)
    return {"enabled": record["enabled"], "skills": circuit_management.SKILLS,
            "questions": circuit_management.catalog(record)}


@router.put("/circuit")
def update_circuit(payload: circuit_management.CircuitControls, request: Request):
    require_operator(request)
    return circuit_management.set_controls(payload)


@router.put("/circuit/questions/{slug}")
def update_circuit_question(slug: str, payload: circuit_management.CircuitQuestion, request: Request):
    require_operator(request)
    return circuit_management.save_question(slug, payload)


@router.get("")
def dashboard(request: Request, response: Response):
    require_operator(request)
    response.headers["Cache-Control"] = "private, no-store"
    now = int(time.time())
    with store.db() as connection:
        jobs = dict(connection.execute("""
            SELECT kind, COUNT(*) FROM assessment_jobs
            WHERE kind IN ('rubric', 'submission') GROUP BY kind
        """).fetchall())
        clients = operations_metrics.workspace_totals(connection, now)
        users = operations_metrics.account_totals(connection)
        assessment_activity = operations_metrics.assessment_activity(connection, now)
        mail = dict(connection.execute(store.sql("""
            SELECT status, COUNT(*) FROM email_outbox
            WHERE status = 'pending' OR available_at >= ? GROUP BY status
        """), (now - 86400,)))
        audit = connection.execute("""
            SELECT a.action, c.organization, a.occurred
            FROM operator_audit a JOIN client_workspaces c ON c.workspace_id = a.workspace_id
            ORDER BY a.occurred DESC, a.id DESC LIMIT 20
        """).fetchall()
    return {
        "clients": clients,
        "users": users,
        "assessments": assessment_activity,
        "generated_at": now,
        "services": {"redis": cache.status(), "laya": intelligence.laya_status(),
                     "rubric_jobs": jobs.get("rubric", 0), "submissions": jobs.get("submission", 0)},
        "mail_mode": notifications.mail_mode(),
        "mail": {status: mail.get(status, 0) for status in ("pending", "sent", "failed", "skipped")},
        "database": "postgres" if store.DATABASE_URL else "sqlite",
        "audit": [dict(action=action, workspace=name, occurred=occurred) for action, name, occurred in audit],
    }


def admin_invitation(connection, workspace, email, operator, action):
    token, signature, expires = staff.mint(connection, workspace[0], email, "admin", None, 86400)
    queued = notifications.enqueue(connection, "admin_invite", signature, email, {
        "workspace": workspace[1], "token": token, "expires": expires,
    }, expires=expires)
    connection.execute(store.sql("""
        INSERT INTO operator_audit (id, workspace_id, actor_id, action, occurred) VALUES (?, ?, ?, ?, ?)
    """), (secrets.token_hex(16), workspace[0], operator, action, int(time.time())))
    return {"id": workspace[0], "token": token, "expires": expires, "email_queued": queued}


@router.post("/clients", status_code=201)
def create_client(payload: ClientSetup, request: Request):
    operator = require_operator(request)
    accounts.limit(request, "operator-create", 30)
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Enter a workspace name.")
    with store.db() as connection:
        check_recipient(connection, payload.email)
        workspace = (secrets.token_hex(16), name)
        connection.execute(store.sql("INSERT INTO workspaces (id, name) VALUES (?, ?)"), workspace)
        connection.execute(store.sql("INSERT INTO client_workspaces (workspace_id, organization, created) VALUES (?, ?, ?)"),
                           (workspace[0], name, int(time.time())))
        return admin_invitation(connection, workspace, payload.email, operator, "Workspace created")


def check_recipient(connection, email):
    if accounts.retired_email(email):
        raise HTTPException(409, "Use the administrator’s own email address.")
    record = connection.execute(store.sql(f"""
        SELECT {staff.ACCOUNT_ROLE}, d.id FROM users u
        LEFT JOIN demo_workspaces d ON d.id = u.workspace_id {staff.GRANT_JOIN} WHERE u.email = ?
    """), (email,)).fetchone()
    if record and (record[0] != "candidate" or record[1]):
        raise HTTPException(409, "That account already belongs to a staff team. Use the new administrator’s email.")


@router.post("/clients/{workspace_id}/invite", status_code=201)
def reissue_client_invitation(workspace_id: str, payload: accounts.Invitation, request: Request):
    operator = require_operator(request)
    accounts.limit(request, "operator-reissue", 30)
    with store.db() as connection:
        locked = connection.execute(store.sql("""
            UPDATE client_workspaces SET created = created WHERE workspace_id = ? RETURNING workspace_id
        """), (workspace_id,)).fetchone()
        if not locked:
            raise HTTPException(404, "Client workspace not found.")
        if connection.execute(store.sql("""
            SELECT 1 FROM staff_grants WHERE workspace_id = ? AND role = 'admin'
        """), (workspace_id,)).fetchone():
            raise HTTPException(409, "This workspace already has an administrator.")
        check_recipient(connection, payload.email)
        workspace = connection.execute(store.sql("SELECT id, name FROM workspaces WHERE id = ?"),
                                       (workspace_id,)).fetchone()
        connection.execute(store.sql("""
            DELETE FROM staff_invitations WHERE workspace_id = ? AND role = 'admin' AND claimed = 0
        """), (workspace_id,))
        return admin_invitation(connection, workspace, payload.email, operator, "Admin invitation renewed")


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE, "")
    if len(token) == 43:
        with store.db() as connection:
            connection.execute(store.sql("DELETE FROM operator_sessions WHERE token = ?"), (accounts.digest(token),))
    response.delete_cookie(COOKIE, path="/api/v1/operations", httponly=True, samesite="strict",
                           secure=request.url.scheme == "https" or bool(os.getenv("PROOFLOOP_PROXY_TOKEN")))
