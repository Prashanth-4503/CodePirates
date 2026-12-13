"""Email-bound invitations and explicit workspace staff grants."""
import hashlib
import os
import secrets
import time
from typing import NamedTuple

from fastapi import HTTPException

from .store import sql

ACCOUNT_ROLE = "COALESCE(g.role, 'candidate')"
GRANT_JOIN = "LEFT JOIN staff_grants g ON g.user_id = u.id AND g.workspace_id = u.workspace_id"
ACTIVE_ISSUER = """
    workspace_id NOT IN (SELECT id FROM demo_workspaces) AND (role = 'admin' OR EXISTS (
        SELECT 1
        FROM users u
        LEFT JOIN demo_workspaces d ON d.id = u.workspace_id
        LEFT JOIN staff_grants g ON g.user_id = u.id AND g.workspace_id = u.workspace_id
        WHERE u.id = staff_invitations.issuer_id AND u.workspace_id = staff_invitations.workspace_id
          AND d.id IS NULL AND g.role = 'admin'
    ))
"""


class Membership(NamedTuple):
    workspace_id: str
    workspace: str
    role: str
    demo: bool


def invitation_error():
    return HTTPException(400, "This staff invitation has expired, was used, or belongs to a different email.")


def mint(connection, workspace_id, email, role, issuer_id, seconds):
    token = secrets.token_urlsafe(32)
    signature = hashlib.sha256(token.encode()).hexdigest()
    expires = int(time.time()) + seconds
    connection.execute(sql("""
        DELETE FROM staff_invitations WHERE workspace_id = ? AND email = ? AND role = ? AND claimed = 0
    """), (workspace_id, email, role))
    connection.execute(sql("""
        INSERT INTO staff_invitations (token, workspace_id, email, role, issuer_id, expires)
        VALUES (?, ?, ?, ?, ?, ?)
    """), (signature, workspace_id, email, role, issuer_id, expires))
    return token, signature, expires


def prepare_initial_admin_invitation(connection, signature, user_id, email):
    """Register a deployment-approved invitation within its Google acceptance transaction."""
    config = os.getenv("PROOFLOOP_INITIAL_ADMIN_INVITATION", "").split(":")
    if len(config) != 4 or not secrets.compare_digest(config[0].encode(), signature.encode()):
        return
    _, recipient, workspace_id, expiry = config
    expires = int(expiry) if len(expiry) == 10 and expiry.isascii() and expiry.isdecimal() else 0
    if user_id != recipient or not 0 < expires - int(time.time()) <= 86400:
        raise invitation_error()

    # Lock the recipient while verifying their current workspace, before accepting the grant.
    locked = connection.execute(sql("""
        UPDATE users SET name = name WHERE id = ? AND email = ? AND workspace_id = ?
          AND NOT EXISTS (SELECT 1 FROM demo_workspaces WHERE id = ?)
        RETURNING id
    """), (user_id, email, workspace_id, workspace_id)).fetchone()
    if not locked:
        raise invitation_error()
    connection.execute(sql("""
        INSERT INTO staff_invitations (token, workspace_id, email, role, expires)
        VALUES (?, ?, ?, 'admin', ?)
        ON CONFLICT (token) DO NOTHING
    """), (signature, workspace_id, email, expires))


def claim(connection, signature, email):
    initial = connection.execute(sql("""
        UPDATE client_workspaces SET created = created WHERE workspace_id = (
            SELECT workspace_id FROM staff_invitations WHERE token = ? AND email = ? AND role = 'admin'
        ) RETURNING workspace_id
    """), (signature, email)).fetchone()
    if initial and connection.execute(sql("""
        SELECT 1 FROM staff_grants WHERE workspace_id = ? AND role = 'admin'
    """), initial).fetchone():
        raise invitation_error()
    row = connection.execute(sql(f"""
        UPDATE staff_invitations
        SET claimed = 1
        WHERE token = ? AND email = ? AND expires > ? AND claimed = 0
          AND {ACTIVE_ISSUER}
        RETURNING workspace_id, role
    """), (signature, email, int(time.time()))).fetchone()
    if not row:
        raise invitation_error()
    workspace_id, role = row
    workspace, demo = connection.execute(sql("""
        SELECT w.name, d.id FROM workspaces w LEFT JOIN demo_workspaces d ON d.id = w.id WHERE w.id = ?
    """), (workspace_id,)).fetchone()
    return Membership(workspace_id, workspace, role, bool(demo))


def pending(connection, signature, email, now):
    return connection.execute(sql(f"""
        SELECT 1 FROM staff_invitations WHERE token = ? AND email = ?
          AND claimed = 0 AND expires > ? AND {ACTIVE_ISSUER}
    """), (signature, email, now)).fetchone()


def grant(connection, user_id, membership):
    connection.execute(sql("""
        INSERT INTO staff_grants (user_id, workspace_id, role) VALUES (?, ?, ?)
        ON CONFLICT (user_id) DO UPDATE SET workspace_id = excluded.workspace_id, role = excluded.role
    """), (user_id, membership.workspace_id, membership.role))
