import json
import logging
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

from .catalog import TEMPLATES

DATABASE_URL = os.getenv("DATABASE_URL") or ""
SQLITE_PATH = Path(os.getenv("SQLITE_PATH", "data/proofloop.sqlite3"))
DATABASE_STARTUP = []
_pool = None


def startup(*, pooled=False):
    global DATABASE_URL
    migrating = bool(DATABASE_URL and os.getenv("PROOFLOOP_IMPORT_SQLITE") == "1" and SQLITE_PATH.exists())
    marker = SQLITE_PATH.with_suffix(".postgres-active")
    if marker.exists() and not DATABASE_URL:
        raise RuntimeError("Keep DATABASE_URL configured after importing the existing workspace data.")
    alternatives = os.getenv("PROOFLOOP_DATABASE_FALLBACKS", "").splitlines()
    if not DATABASE_URL or (not migrating and not alternatives):
        if pooled:
            open_pool()
        try:
            initialize()
        except BaseException:
            if pooled:
                close_pool()
            raise
        return

    from psycopg import OperationalError
    from urllib.parse import urlsplit

    DATABASE_STARTUP.clear()
    last_error = None
    for candidate in (DATABASE_URL, *filter(None, alternatives)):
        DATABASE_URL = candidate
        try:
            # Reuse the connection selected for the probe to run the migrations.
            import psycopg
            probe = psycopg.connect(candidate, connect_timeout=5, prepare_threshold=None)
        except OperationalError as error:
            message = str(error).casefold()
            reason = ("authentication" if any(term in message for term in ("authentication", "tenant", "password failed"))
                      else "tls" if any(term in message for term in ("certificate", "ssl", "tls")) else "network")
            DATABASE_STARTUP.append({"host": urlsplit(candidate).hostname, "result": reason})
            last_error = error
            continue
        with probe:
            initialize(probe)
        if pooled:
            open_pool()
        if migrating:
            marker.touch()
        DATABASE_STARTUP.append({"host": urlsplit(candidate).hostname, "result": "connected"})
        return
    if marker.exists() or not migrating:
        raise RuntimeError("The configured Postgres endpoints are unavailable.") from last_error
    # A failed first connection must leave the existing workspace usable.
    logging.getLogger(__name__).warning("Postgres cutover unavailable. Keeping the existing SQLite database.")
    DATABASE_URL = ""
    initialize()


def open_pool():
    global _pool
    if not DATABASE_URL:
        return
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        # Size the pool to the database's connection budget per API replica. Each proctored
        # candidate sends a heartbeat about every 10 seconds; see scripts/load_proctoring.py.
        DATABASE_URL, open=False, min_size=2, max_size=int(os.getenv("PROOFLOOP_DB_POOL_MAX", "8")), timeout=4,
        kwargs={"connect_timeout": 5, "prepare_threshold": None},
        check=ConnectionPool.check_connection,
    )
    try:
        pool.open(wait=True, timeout=12)
    except BaseException:
        pool.close()
        raise
    _pool = pool


def close_pool():
    global _pool
    if _pool is not None:
        pool, _pool = _pool, None
        pool.close()


@contextmanager
def db():
    if DATABASE_URL:
        if _pool is not None:
            with _pool.connection() as connection:
                yield connection
            return
        import psycopg
        with psycopg.connect(DATABASE_URL) as connection:
            yield connection
        return

    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(SQLITE_PATH, timeout=10)
    try:
        connection.execute("PRAGMA busy_timeout = 10000")
        with connection:
            yield connection
    finally:
        connection.close()

def sql(query):
    return query.replace("?", "%s") if DATABASE_URL else query

def initialize(probe=None):
    supabase_scheduler = DATABASE_URL and os.getenv("PROOFLOOP_SUPABASE_SCHEDULER") == "1"
    # Pipeline DDL on one connection under the same transaction advisory lock.
    # Result-dependent reads (import and backfill markers) synchronize the pipeline.
    with (nullcontext(probe) if probe is not None else db()) as connection, (
        connection.pipeline() if DATABASE_URL else nullcontext()
    ):
        if DATABASE_URL:
            connection.execute("SELECT pg_advisory_xact_lock(368604941)")
        connection.execute("CREATE TABLE IF NOT EXISTS challenges (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        connection.execute("""CREATE TABLE IF NOT EXISTS challenge_catalog_revision (
            id INTEGER PRIMARY KEY CHECK (id = 1), revision TEXT NOT NULL
        )""")
        if DATABASE_URL:
            connection.execute("ALTER TABLE challenge_catalog_revision ENABLE ROW LEVEL SECURITY")
        connection.execute(sql("""
            INSERT INTO challenge_catalog_revision (id, revision) VALUES (1, ?) ON CONFLICT DO NOTHING
        """), (uuid.uuid4().hex,))
        connection.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, data TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0)")
        connection.execute("""CREATE TABLE IF NOT EXISTS assessment_jobs (
            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, available_at DOUBLE PRECISION NOT NULL
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS assessment_jobs_due ON assessment_jobs (kind, available_at)")
        connection.execute("""CREATE TABLE IF NOT EXISTS assessment_integrity (
            session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE, id TEXT NOT NULL,
            label TEXT NOT NULL, received_at DOUBLE PRECISION NOT NULL, observed_at DOUBLE PRECISION,
            PRIMARY KEY (session_id, id)
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS assessment_incident_images (
            session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE, id TEXT NOT NULL,
            jpeg TEXT NOT NULL, expires_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (session_id, id)
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS assessment_images_expiry ON assessment_incident_images (expires_at)")
        # One live browser session per proctored attempt. Kept outside the session record so
        # frequent heartbeats never conflict with the record's optimistic revision.
        connection.execute("""CREATE TABLE IF NOT EXISTS proctor_presence (
            session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
            client TEXT NOT NULL, seen_at DOUBLE PRECISION NOT NULL
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS proctor_presence_seen ON proctor_presence (seen_at)")
        connection.execute("CREATE TABLE IF NOT EXISTS application_imports (id TEXT PRIMARY KEY)")
        if DATABASE_URL:
            connection.execute("ALTER TABLE assessment_jobs ENABLE ROW LEVEL SECURITY")
            connection.execute("ALTER TABLE assessment_integrity ENABLE ROW LEVEL SECURITY")
            connection.execute("ALTER TABLE assessment_incident_images ENABLE ROW LEVEL SECURITY")
            connection.execute("ALTER TABLE proctor_presence ENABLE ROW LEVEL SECURITY")
        if supabase_scheduler:
            connection.execute("GRANT SELECT (kind, available_at) ON assessment_jobs TO postgres")
            connection.execute("GRANT DELETE, SELECT (expires_at) ON assessment_incident_images TO postgres")
        connection.execute("CREATE TABLE IF NOT EXISTS race_rooms (code TEXT PRIMARY KEY, data TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0)")
        connection.execute("CREATE TABLE IF NOT EXISTS circuit_settings (id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS demo_workspaces (id TEXT PRIMARY KEY REFERENCES workspaces(id), token TEXT UNIQUE NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, role TEXT NOT NULL, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, password_hash TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS account_profiles (user_id TEXT PRIMARY KEY REFERENCES users(id), avatar TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS account_sessions (token TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires BIGINT NOT NULL)")
        # Retire only sandbox identities. Preserve referenced audit records.
        connection.execute("""DELETE FROM account_sessions WHERE user_id IN
            (SELECT id FROM users WHERE workspace_id IN (SELECT id FROM demo_workspaces))""")
        connection.execute("""UPDATE users SET password_hash = '' WHERE password_hash <> ''
            AND workspace_id IN (SELECT id FROM demo_workspaces)""")
        connection.execute("CREATE TABLE IF NOT EXISTS team_invitations (token TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, email TEXT NOT NULL, expires BIGINT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS staff_grants (
                user_id TEXT PRIMARY KEY REFERENCES users(id),
                workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                role TEXT NOT NULL CHECK (role IN ('admin', 'evaluator'))
            )
        """)
        connection.execute("CREATE INDEX IF NOT EXISTS staff_grants_workspace ON staff_grants (workspace_id, role)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS staff_invitations (
                token TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                email TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'evaluator')),
                issuer_id TEXT REFERENCES users(id),
                expires BIGINT NOT NULL,
                claimed INTEGER NOT NULL DEFAULT 0,
                CHECK ((role = 'admin' AND issuer_id IS NULL) OR (role = 'evaluator' AND issuer_id IS NOT NULL))
            )
        """)
        connection.execute("CREATE INDEX IF NOT EXISTS staff_invitations_workspace_email ON staff_invitations (workspace_id, email)")
        if DATABASE_URL:
            connection.execute("ALTER TABLE staff_grants ENABLE ROW LEVEL SECURITY")
            connection.execute("ALTER TABLE staff_invitations ENABLE ROW LEVEL SECURITY")
        connection.execute("CREATE TABLE IF NOT EXISTS request_limits (id TEXT PRIMARY KEY, until BIGINT NOT NULL, hits INTEGER NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS workspace_challenges (workspace_id TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (workspace_id, id))")
        connection.execute("CREATE TABLE IF NOT EXISTS drives (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL, opens BIGINT NOT NULL, closes BIGINT NOT NULL, challenges TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS individual_assessments (drive_id TEXT PRIMARY KEY)")
        connection.execute("CREATE INDEX IF NOT EXISTS drives_workspace ON drives (workspace_id, opens)")
        connection.execute("CREATE TABLE IF NOT EXISTS drive_invites (code TEXT PRIMARY KEY, drive_id TEXT NOT NULL, candidate TEXT NOT NULL, challenge_id TEXT NOT NULL, session_id TEXT UNIQUE)")
        connection.execute("CREATE INDEX IF NOT EXISTS drive_invites_drive ON drive_invites (drive_id)")
        connection.execute("CREATE TABLE IF NOT EXISTS session_workspaces (session_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, drive_id TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS candidate_attempts (session_id TEXT PRIMARY KEY REFERENCES sessions(id), user_id TEXT NOT NULL REFERENCES users(id))")
        connection.execute("CREATE INDEX IF NOT EXISTS candidate_attempts_user ON candidate_attempts (user_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS session_workspaces_owner ON session_workspaces (workspace_id, drive_id)")
        connection.execute("CREATE TABLE IF NOT EXISTS google_identities (subject TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id))")
        connection.execute("CREATE TABLE IF NOT EXISTS google_flows (state TEXT PRIMARY KEY, data TEXT NOT NULL, expires BIGINT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS password_resets (token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires BIGINT NOT NULL)")
        connection.execute("CREATE INDEX IF NOT EXISTS password_resets_user ON password_resets (user_id)")
        # Only password sign-ups made after verification shipped are listed, so earlier accounts stay verified.
        connection.execute("CREATE TABLE IF NOT EXISTS unverified_emails (user_id TEXT PRIMARY KEY REFERENCES users(id))")
        connection.execute("""CREATE TABLE IF NOT EXISTS email_verifications (
            token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires BIGINT NOT NULL, invitation TEXT)""")
        connection.execute("CREATE INDEX IF NOT EXISTS email_verifications_user ON email_verifications (user_id)")
        connection.execute("CREATE TABLE IF NOT EXISTS email_outbox (id TEXT PRIMARY KEY, kind TEXT NOT NULL, recipient TEXT NOT NULL, data TEXT NOT NULL, available_at BIGINT NOT NULL, expires BIGINT, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, claim_id TEXT, claim_until BIGINT NOT NULL DEFAULT 0, provider_id TEXT)")
        connection.execute("CREATE INDEX IF NOT EXISTS email_outbox_due ON email_outbox (available_at, id) WHERE status = 'pending'")
        connection.execute("CREATE INDEX IF NOT EXISTS email_outbox_status_time ON email_outbox (status, available_at)")
        connection.execute("""CREATE TABLE IF NOT EXISTS operator_sessions (
            token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires BIGINT NOT NULL
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS client_workspaces (
            workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id), organization TEXT NOT NULL, created BIGINT NOT NULL
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS operator_audit (
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES client_workspaces(workspace_id),
            actor_id TEXT NOT NULL REFERENCES users(id), action TEXT NOT NULL, occurred BIGINT NOT NULL
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS operator_audit_recent ON operator_audit (occurred DESC, id DESC)")
        connection.execute("""CREATE TABLE IF NOT EXISTS training_cohorts (
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
            name TEXT NOT NULL, created BIGINT NOT NULL
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS training_cohort_workspace ON training_cohorts (workspace_id, created DESC)")
        connection.execute("""CREATE TABLE IF NOT EXISTS training_members (
            id TEXT PRIMARY KEY, cohort_id TEXT NOT NULL REFERENCES training_cohorts(id),
            name TEXT NOT NULL, email TEXT NOT NULL, department TEXT NOT NULL, external_id TEXT NOT NULL,
            account_id TEXT REFERENCES users(id), UNIQUE (cohort_id, email)
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS training_member_account ON training_members (account_id)")
        connection.execute("""CREATE TABLE IF NOT EXISTS training_rounds (
            drive_id TEXT PRIMARY KEY REFERENCES drives(id), cohort_id TEXT NOT NULL REFERENCES training_cohorts(id)
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS training_round_cohort ON training_rounds (cohort_id)")
        connection.execute("""CREATE TABLE IF NOT EXISTS training_invites (
            code TEXT PRIMARY KEY REFERENCES drive_invites(code), member_id TEXT NOT NULL REFERENCES training_members(id)
        )""")
        connection.execute("CREATE INDEX IF NOT EXISTS training_invite_member ON training_invites (member_id)")
        connection.execute("""CREATE TABLE IF NOT EXISTS workspace_ai (
            workspace_id TEXT PRIMARY KEY, model TEXT NOT NULL, encrypted TEXT NOT NULL,
            suffix TEXT NOT NULL, revision INTEGER NOT NULL, updated BIGINT NOT NULL)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS retests (
            drive_id TEXT PRIMARY KEY REFERENCES drives(id), original TEXT UNIQUE NOT NULL,
            parent_drive TEXT NOT NULL REFERENCES drives(id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS pilot_requests (
            id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL, organization TEXT NOT NULL, email TEXT NOT NULL,
            audience TEXT NOT NULL, size_band TEXT NOT NULL, status TEXT NOT NULL, created BIGINT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1)""")
        connection.execute("CREATE INDEX IF NOT EXISTS pilot_requests_queue ON pilot_requests (status, created, id)")
        if DATABASE_URL:
            for table in ("unverified_emails", "email_verifications", "pilot_requests", "workspace_ai", "retests", "operator_sessions", "client_workspaces", "operator_audit", "training_cohorts",
                          "training_members", "training_rounds", "training_invites", "circuit_settings"):
                connection.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        if supabase_scheduler:
            connection.execute("GRANT SELECT (opens) ON drives TO postgres")
            connection.execute("GRANT SELECT (status, available_at, claim_until) ON email_outbox TO postgres")
        import_legacy_sqlite(connection)
        if connection.execute("""
            INSERT INTO application_imports VALUES ('assessment-jobs-v1') ON CONFLICT DO NOTHING RETURNING id
        """).fetchone():
            stage = "data::jsonb ->> 'stage'" if DATABASE_URL else "json_extract(data, '$.stage')"
            for (data,) in connection.execute(f"SELECT data FROM sessions WHERE {stage} IN ('build', 'debug')"):
                index_assessment_job(connection, json.loads(data))
        connection.execute("INSERT INTO circuit_settings (id, data) VALUES (1, '{}') ON CONFLICT DO NOTHING")
        for challenge in TEMPLATES:
            practice = json.dumps({**challenge, "published": True})
            connection.execute(sql("INSERT INTO challenges (id, data) VALUES (?, ?) ON CONFLICT (id) DO NOTHING"),
                               (challenge["id"], practice))
            # These starter exercises were already available to signed-in candidates.
            # Upgrade untouched seed rows so they stay available in the shared practice catalog.
            if not challenge["published"]:
                connection.execute(sql("UPDATE challenges SET data = ? WHERE id = ? AND data = ?"),
                                   (practice, challenge["id"], json.dumps(challenge)))


def import_legacy_sqlite(destination):
    if not DATABASE_URL or os.getenv("PROOFLOOP_IMPORT_SQLITE") != "1" or not SQLITE_PATH.exists():
        return
    # The named API Sandbox is stopped before its successor imports the snapshot.
    # Copy the old rows and the import marker in one destination transaction.
    tables = (
        "pilot_requests", "challenges", "sessions", "race_rooms", "workspaces", "demo_workspaces", "users",
        "account_profiles", "account_sessions", "team_invitations", "staff_grants", "staff_invitations", "request_limits",
        "workspace_challenges", "drives", "individual_assessments", "drive_invites", "workspace_ai", "retests",
        "session_workspaces", "candidate_attempts", "google_identities", "google_flows",
        "password_resets", "email_outbox", "client_workspaces", "operator_audit",
        "training_cohorts", "training_members", "training_rounds", "training_invites", "circuit_settings",
    )
    from psycopg import sql as pg

    destination.execute("CREATE TABLE IF NOT EXISTS application_imports (id TEXT PRIMARY KEY)")
    imported = destination.execute("INSERT INTO application_imports VALUES ('sandbox-sqlite-v1') ON CONFLICT DO NOTHING RETURNING id").fetchone()
    if not imported:
        return
    with closing(sqlite3.connect(SQLITE_PATH.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        source.execute("BEGIN")
        existing = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in tables:
            if table not in existing:
                continue
            rows = source.execute(f'SELECT * FROM "{table}"')
            columns = [item[0] for item in rows.description]
            names = pg.SQL(", ").join(map(pg.Identifier, columns))
            values = pg.SQL(", ").join([pg.Placeholder()] * len(columns))
            statement = pg.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING").format(pg.Identifier(table), names, values)
            with destination.cursor() as cursor:
                while batch := rows.fetchmany(250):
                    cursor.executemany(statement, batch)

def collection(table):
    with db() as connection:
        return [json.loads(row[0]) for row in connection.execute(f"SELECT data FROM {table}").fetchall()]

def get(table, key):
    with db() as connection:
        columns = "data, revision" if table == "sessions" else "data"
        row = connection.execute(sql(f"SELECT {columns} FROM {table} WHERE id = ?"), (key,)).fetchone()
    if row is None:
        return None
    data = json.loads(row[0])
    if table == "sessions":
        data["_revision"] = row[1]
    return data

def challenge_catalog_revision():
    with db() as connection:
        return connection.execute("SELECT revision FROM challenge_catalog_revision WHERE id = 1").fetchone()[0]


def write_challenge(record):
    with db() as connection:
        connection.execute(sql("INSERT INTO challenges (id, data) VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET data = excluded.data"),
                           (record["id"], json.dumps(record)))
        connection.execute(sql("UPDATE challenge_catalog_revision SET revision = ? WHERE id = 1"),
                           (uuid.uuid4().hex,))

def create_session(record):
    with db() as connection:
        insert_session(connection, record)
    record["_revision"] = 0

def insert_session(connection, record):
    connection.execute(sql("INSERT INTO sessions (id, data) VALUES (?, ?)"),
                       (record["id"], json.dumps(record)))
    index_assessment_job(connection, record)


def index_assessment_job(connection, record):
    operation = record.get("operation") or {}
    queued = operation.get("kind") == "submit" and "final" in operation
    rubric = record.get("rubric_job")
    if not record["synthetic"] and (queued or rubric or record["stage"] in ("build", "debug")):
        if queued:
            kind, due = "submission", operation["until"]
        elif rubric:
            kind, due = "rubric", rubric["until"]
        else:
            kind, due = "deadline", max(record["deadline"], operation.get("until", 0))
        connection.execute(sql("""
            INSERT INTO assessment_jobs (session_id, kind, available_at) VALUES (?, ?, ?)
            ON CONFLICT (session_id) DO UPDATE SET kind = excluded.kind, available_at = excluded.available_at
        """), (record["id"], kind, due))
    else:
        connection.execute(sql("DELETE FROM assessment_jobs WHERE session_id = ?"), (record["id"],))


def due_assessments(kind, now, limit=12):
    with db() as connection:
        return [row[0] for row in connection.execute(sql("""
            SELECT session_id FROM assessment_jobs WHERE kind = ? AND available_at <= ?
            ORDER BY available_at, session_id LIMIT ?
        """), (kind, now, limit))]


def record_integrity(session_id, event_id, label, received_at, observed_at):
    with db() as connection:
        connection.execute(sql("""
            INSERT INTO assessment_integrity (session_id, id, label, received_at, observed_at)
            SELECT ?, ?, ?, ?, ? WHERE
                (SELECT count(*) FROM assessment_integrity WHERE session_id = ?) < 500
            ON CONFLICT DO NOTHING
        """), (session_id, event_id, label, received_at, observed_at, session_id))


def claim_presence(session_id, client, now, stale_after):
    """Atomically bind the attempt to `client`.

    Succeeds when no session holds the attempt, when `client` already holds it, or when the
    holder has been silent for longer than `stale_after` seconds. Returns the previous holder
    as (client, seen_at) when the claim succeeded by taking over, None for a fresh or renewed
    claim, and False when another live session holds the attempt.
    """
    with db() as connection:
        previous = connection.execute(sql("SELECT client, seen_at FROM proctor_presence WHERE session_id = ?"),
                                      (session_id,)).fetchone()
        claimed = connection.execute(sql("""
            INSERT INTO proctor_presence (session_id, client, seen_at) VALUES (?, ?, ?)
            ON CONFLICT (session_id) DO UPDATE SET client = excluded.client, seen_at = excluded.seen_at
            WHERE proctor_presence.client = excluded.client OR proctor_presence.seen_at < ?
        """), (session_id, client, now, now - stale_after)).rowcount
    if not claimed:
        return False
    if previous and previous[0] != client:
        return (previous[0], previous[1])
    return None


def live_attempts(workspace_id, since):
    """Attempts with a browser session seen after `since`, newest first.

    Only attempts that currently hold presence are loaded, so a dashboard poll stays cheap
    however many past attempts the workspace has.
    """
    query = """
        SELECT s.data, p.seen_at, d.name, i.candidate
        FROM proctor_presence p JOIN sessions s ON s.id = p.session_id
        JOIN session_workspaces scope ON scope.session_id = s.id
        LEFT JOIN drives d ON d.id = scope.drive_id AND d.workspace_id = scope.workspace_id
        LEFT JOIN drive_invites i ON i.drive_id = scope.drive_id AND i.session_id = s.id
        WHERE p.seen_at > ? AND """
    params = [since]
    if workspace_id is None:
        query += "scope.workspace_id IS NULL"
    else:
        query += "scope.workspace_id = ?"
        params.append(workspace_id)
    with db() as connection:
        rows = connection.execute(sql(query + " ORDER BY p.seen_at DESC LIMIT 2000"), params).fetchall()
    result = []
    for data, seen_at, group, candidate in rows:
        profile = json.loads(candidate) if candidate else {}
        result.append((json.loads(data), seen_at, group, profile.get("email")))
    return result


def delete_incident_media(session_id):
    with db() as connection:
        return connection.execute(sql("DELETE FROM assessment_incident_images WHERE session_id = ?"),
                                  (session_id,)).rowcount


def renew_presence(session_id, client, now, min_interval=5):
    """Heartbeat path: one statement, and no write at all when renewed in the last few seconds.

    Returns False when another session now holds the attempt.
    """
    with db() as connection:
        connection.execute(sql("""
            UPDATE proctor_presence SET seen_at = ?
            WHERE session_id = ? AND client = ? AND seen_at < ?
        """), (now, session_id, client, now - min_interval))
        row = connection.execute(sql("SELECT client FROM proctor_presence WHERE session_id = ?"),
                                 (session_id,)).fetchone()
    return bool(row and row[0] == client)


def release_presence(session_id, client):
    with db() as connection:
        connection.execute(sql("DELETE FROM proctor_presence WHERE session_id = ? AND client = ?"), (session_id, client))


def integrity_events(session_id):
    with db() as connection:
        return [{"type": label, "at": received_at, "client_reported": True,
                 "observed_at": observed_at} for label, received_at, observed_at in connection.execute(sql("""
            SELECT label, received_at, observed_at FROM assessment_integrity
            WHERE session_id = ? ORDER BY received_at, id
        """), (session_id,))]

def evaluation_records(workspace_id, drive_id=None, source=None, group_id=None, *, fingerprint=False, attempt_id=None):
    query = """
        SELECT s.data, s.revision, d.id, d.name, a.drive_id, c.id, c.name, i.candidate
        FROM sessions s LEFT JOIN session_workspaces scope ON scope.session_id = s.id
        LEFT JOIN drives assigned ON assigned.id = scope.drive_id AND assigned.workspace_id = scope.workspace_id
        LEFT JOIN drive_invites i ON i.drive_id = assigned.id AND i.session_id = s.id
        LEFT JOIN retests rt ON rt.drive_id = assigned.id
        LEFT JOIN drives d ON d.id = COALESCE(rt.parent_drive, scope.drive_id) AND d.workspace_id = scope.workspace_id
        LEFT JOIN individual_assessments a ON a.drive_id = d.id
        LEFT JOIN training_rounds t ON t.drive_id = d.id
        LEFT JOIN training_cohorts c ON c.id = t.cohort_id AND c.workspace_id = scope.workspace_id
        WHERE """
    params = []
    if workspace_id is None:
        query += "scope.workspace_id IS NULL"
    else:
        query += "scope.workspace_id = ?"
        params.append(workspace_id)
    if attempt_id is not None:
        query += " AND s.id = ?"
        params.append(attempt_id)
    if drive_id:
        query += " AND (scope.drive_id = ? OR d.id = ?)"
        params.append(drive_id)
        params.append(drive_id)
    if group_id:
        query += " AND c.id = ?" if source == "cohort" else " AND d.id = ?"
        params.append(group_id)
    with db() as connection:
        if fingerprint:
            # A new attempt, staff decision, changed grouping or any saved revision invalidates the projection.
            query = query.replace("SELECT s.data,", "SELECT s.id,") + " ORDER BY s.id"
            return connection.execute(sql(query), params).fetchall()
        rows = connection.execute(sql(query), params).fetchall()
    records = []
    for data, revision, campaign, title, individual, cohort, cohort_name, candidate in rows:
        record = json.loads(data)
        if record["synthetic"]:
            report = {"source": "synthetic"}
        elif cohort:
            report = {"source": "cohort", "group_id": cohort, "group_name": cohort_name, "round_name": title}
        elif campaign:
            report = {"source": "individual" if individual else "placement", "group_id": campaign, "group_name": title}
        else:
            report = {"source": "practice"}
        if source is None or report["source"] == source:
            # Roster identity stays outside the stored session and candidate views.
            if candidate:
                profile = json.loads(candidate)
                report.update({"candidate_" + field: profile[field] for field in
                               ("email", "external_id", "department") if profile.get(field)})
            records.append(({**record, "_revision": revision}, report))
    return records

def session_workspace(session_id):
    with db() as connection:
        row = connection.execute(sql("SELECT workspace_id FROM session_workspaces WHERE session_id = ?"), (session_id,)).fetchone()
    return row[0] if row else None

def candidate_records(user_id):
    with db() as connection:
        rows = connection.execute(sql("""
            SELECT s.data, s.revision FROM candidate_attempts a JOIN sessions s ON s.id = a.session_id
            WHERE a.user_id = ?
        """), (user_id,))
        return [{**json.loads(data), "_revision": revision} for data, revision in rows]

def create_candidate_attempt(record, workspace_id, user_id):
    with db() as connection:
        # Lock the account while checking for a resumable attempt and inserting its replacement.
        connection.execute(sql("UPDATE users SET name = name WHERE id = ?"), (user_id,))
        rows = connection.execute(sql("""
            SELECT s.data, s.revision FROM candidate_attempts a JOIN sessions s ON s.id = a.session_id WHERE a.user_id = ?
        """), (user_id,))
        for data, revision in rows:
            existing = json.loads(data)
            same_challenge = (bool(existing.get("practice")) == bool(record.get("practice")) and
                              not existing.get("training_round") and
                              existing["challenge"]["id"] == record["challenge"]["id"])
            disqualified = (existing["stage"] == "disqualified" and
                            existing["challenge"]["version"] == record["challenge"]["version"])
            active = existing["stage"] in ("setup", "build", "debug") and existing["deadline"] > record["started"]
            if same_challenge and (active or disqualified):
                return {**existing, "_revision": revision}
        insert_session(connection, record)
        connection.execute(sql("INSERT INTO session_workspaces (session_id, workspace_id, drive_id) VALUES (?, ?, '')"),
                           (record["id"], workspace_id))
        connection.execute(sql("INSERT INTO candidate_attempts (session_id, user_id) VALUES (?, ?)"), (record["id"], user_id))
    return record

def workspace_challenges(workspace_id):
    records = {challenge["id"]: {**challenge, "published": True} for challenge in TEMPLATES}
    with db() as connection:
        for key, data in connection.execute(sql("SELECT id, data FROM workspace_challenges WHERE workspace_id = ?"), (workspace_id,)):
            records[key] = json.loads(data)
    return records

def write_workspace_challenge(workspace_id, record):
    with db() as connection:
        connection.execute(sql("INSERT INTO workspace_challenges (workspace_id, id, data) VALUES (?, ?, ?) ON CONFLICT (workspace_id, id) DO UPDATE SET data = excluded.data"),
                           (workspace_id, record["id"], json.dumps(record)))

def save_session(record, notify_completion=False, media=(), notify_phone_review=False):
    revision = record["_revision"]
    payload = {key: value for key, value in record.items() if key != "_revision"}
    with db() as connection:
        changed = connection.execute(sql("UPDATE sessions SET data = ?, revision = revision + 1 WHERE id = ? AND revision = ?"),
                                     (json.dumps(payload), record["id"], revision)).rowcount
        if changed:
            index_assessment_job(connection, record)
            for incident_image in media:
                connection.execute(sql("""INSERT INTO assessment_incident_images
                    (session_id, id, jpeg, expires_at) VALUES (?, ?, ?, ?)"""), (record["id"], *incident_image))
            if notify_phone_review:
                from .notifications import schedule_phone_review
                schedule_phone_review(connection, record)
            if notify_completion:
                from .notifications import assessment_finished
                assessment_finished(connection, record)
    if changed:
        record["_revision"] += 1
    return bool(changed)


def incident_image(session_id, incident_id, now):
    with db() as connection:
        row = connection.execute(sql("""SELECT jpeg FROM assessment_incident_images
            WHERE session_id = ? AND id = ? AND expires_at > ?"""), (session_id, incident_id, now)).fetchone()
    return row[0] if row else None


def purge_incident_images(now):
    with db() as connection:
        connection.execute(sql("DELETE FROM assessment_incident_images WHERE expires_at <= ?"), (now,))
