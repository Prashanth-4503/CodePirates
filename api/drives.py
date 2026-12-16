import io
import json
import re
import secrets
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

import qrcode
from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from pydantic import BaseModel, Field

from . import cache, accounts, notifications, proctoring, rubric, store

router = APIRouter(prefix="/v1")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SETUP_LEAD = 15 * 60
MAX_ROSTER = 500
MAX_FILE = 3_000_000
CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
HEADER_ALIASES = {
    "name": "name", "full name": "name", "candidate name": "name",
    "email": "email", "email address": "email", "candidate email": "email",
    "department": "department", "branch": "department", "program": "department",
    "employee id": "external_id", "candidate id": "external_id", "student id": "external_id", "roll number": "external_id",
}


def read_roster(data):
    if len(data) > MAX_FILE:
        raise HTTPException(413, "Upload an Excel workbook under 3 MB.")
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 160 or sum(x.file_size for x in entries) > 16_000_000:
                raise HTTPException(422, "This workbook exceeds the size limit when opened.")
        book = load_workbook(io.BytesIO(data), read_only=True, keep_links=False)
    except (OSError, ValueError, BadZipFile, KeyError, SyntaxError) as error:
        raise HTTPException(422, "Upload a valid .xlsx workbook.") from error
    try:
        sheet = book.active
        if sheet is None:
            raise HTTPException(422, "The workbook has no worksheet.")
        if sheet.max_row and sheet.max_row > MAX_ROSTER + 1:
            raise HTTPException(422, f"Keep the roster within the first {MAX_ROSTER + 1} worksheet rows.")
        rows = sheet.iter_rows(max_col=30, max_row=MAX_ROSTER + 2)
        first = next(rows, [])
        positions = {}
        for index, cell in enumerate(first):
            name = " ".join(re.sub(r"[_-]", " ", str(cell.value or "")).strip().lower().split())
            key = HEADER_ALIASES.get(name)
            if key:
                if key in positions:
                    raise HTTPException(422, f"The {name} column appears more than once.")
                positions[key] = index
        if not {"name", "email"} <= positions.keys():
            raise HTTPException(422, "The first row needs Name and Email column headers.")
        result, emails, external_ids = [], set(), set()
        for row_number, row in enumerate(rows, start=2):
            if not any(cell.value is not None for cell in row):
                continue
            if len(result) == MAX_ROSTER:
                raise HTTPException(422, f"Use at most {MAX_ROSTER} candidate rows per drive.")
            selected = {key: row[index] for key, index in positions.items()}
            if any(cell.data_type in {"f", "e"} for cell in selected.values()):
                raise HTTPException(422, f"Use plain values in row {row_number}.")
            row_data = {key: str(cell.value).strip() if cell.value is not None else "" for key, cell in selected.items()}
            name, department, external_id = (row_data.get(key, "") for key in ("name", "department", "external_id"))
            if not name or len(name) > 80 or len(department) > 100 or len(external_id) > 100:
                raise HTTPException(422, f"Check the name and field lengths in row {row_number}.")
            try:
                email = accounts.normalized_email(row_data["email"])
            except ValueError as error:
                raise HTTPException(422, f"Enter a valid email in row {row_number}.") from error
            if email in emails or (external_id and external_id.casefold() in external_ids):
                raise HTTPException(422, f"Duplicate email or candidate ID in row {row_number}.")
            emails.add(email)
            if external_id:
                external_ids.add(external_id.casefold())
            result.append({"name": name, "email": email, "department": department, "external_id": external_id})
        if not result:
            raise HTTPException(422, "Add at least one candidate row.")
        return result
    except (OSError, ValueError, TypeError, SyntaxError) as error:
        raise HTTPException(422, "The worksheet could not be read.") from error
    finally:
        book.close()


def drive_state(opens, closes):
    now = time.time()
    return "scheduled" if now < opens else "closed" if now >= closes else "open"


def pick_assignments(pool, count):
    random = secrets.SystemRandom()
    assignments = []
    while len(assignments) < count:
        group = list(pool)
        random.shuffle(group)
        assignments.extend(group)
    return assignments[:count]


def code_for_display(code):
    return "-".join(code[index:index + 4] for index in range(0, len(code), 4))


def checkin_link(origin, code):
    return f"{origin}/join#code={code_for_display(code)}"


def validate_origin(origin):
    try:
        url = urlsplit(origin)
        if url.scheme in ("http", "https") and url.hostname and not (url.username or url.password or url.query or url.fragment) and url.path in ("", "/"):
            return f"{url.scheme}://{url.netloc}"
    except ValueError:
        pass
    raise HTTPException(422, "Use a valid website origin.")


def owned_drive(connection, workspace_id, drive_id):
    row = connection.execute(store.sql("SELECT id, name, opens, closes, challenges FROM drives WHERE id = ? AND workspace_id = ?"),
                             (drive_id, workspace_id)).fetchone()
    if not row:
        raise HTTPException(404, "Placement drive not found.")
    return row


def invite_rows(connection, drive_id):
    return connection.execute(store.sql("""
        SELECT i.code, i.candidate, i.challenge_id, i.session_id, s.data
        FROM drive_invites i LEFT JOIN sessions s ON s.id = i.session_id
        WHERE drive_id = ?
    """), (drive_id,)).fetchall()


def status_for(data):
    if not data:
        return "invited"
    record = json.loads(data)
    action = record.get("decision", {}).get("action")
    if action in ("reject", "retest"):
        return "rejected" if action == "reject" else "retest"
    if record["stage"] in ("complete", "expired", "disqualified"):
        return record["stage"]
    if record["stage"] == "setup" and record["deadline"] > time.time():
        return "setup"
    return "expired" if record["deadline"] <= time.time() else "started"


def full_duration(pool):
    # Frozen on new placement drives only. Older invitations promised a hard stop.
    return all(task.get("full_duration") for task in pool.values())


def drive_view(row, status):
    drive_id, name, opens, closes, encoded = row
    pool = json.loads(encoded)
    return {
        "id": drive_id, "name": name, "opens": opens, "closes": closes,
        "status": drive_state(opens, closes), "count": sum(status.values()),
        "full_duration": full_duration(pool),
        "started": sum(status.values()) - status["invited"] - status["setup"],
        "completed": status["complete"], "status_counts": dict(status),
        "challenges": [{"id": key, "title": item["title"]} for key, item in pool.items()],
    }


def workbook_response(headers, rows, filename, *, sheet_name="Candidates"):
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="363AC7")
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width = min(65, max(16, max(len(str(cell.value or "")) for cell in column) + 3))
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    book.save(buffer)
    return Response(buffer.getvalue(), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/drives/template.xlsx")
def template(request: Request):
    accounts.require(request, admin=True)
    return workbook_response(["Name", "Email", "Department", "Candidate ID"],
                             [["Jordan Ellis", "jordan@example.com", "Computer Science", "S-101"]], "roster-template.xlsx")


@router.post("/drives/preview")
def preview(request: Request, file: Annotated[UploadFile, File()]):
    accounts.require(request, admin=True)
    roster = read_roster(file.file.read(MAX_FILE + 1)) if file.filename and file.filename.lower().endswith(".xlsx") else None
    if roster is None:
        raise HTTPException(422, "Choose an .xlsx workbook.")
    return {"count": len(roster), "sample": roster[:5]}


def campaign_reader(request):
    user = accounts.require(request)
    if user["role"] not in ("admin", "evaluator"):
        raise HTTPException(403, "Only workspace staff can view assessment schedules.")
    return user


@router.get("/drives")
def index(request: Request):
    user = campaign_reader(request)
    return campaign_list(user["workspace_id"], individual=False)


def campaign_list(workspace_id, individual):
    with store.db() as connection:
        condition = "IS NOT NULL" if individual else "IS NULL"
        drives = connection.execute(store.sql(f"""
            SELECT d.id, d.name, d.opens, d.closes, d.challenges FROM drives d
            LEFT JOIN individual_assessments a ON a.drive_id = d.id
            LEFT JOIN training_rounds t ON t.drive_id = d.id
            WHERE d.workspace_id = ? AND t.drive_id IS NULL AND a.drive_id {condition} ORDER BY d.opens DESC
        """), (workspace_id,)).fetchall()
        statuses = {}
        candidates = {}
        for drive_id, encoded_candidate, data in connection.execute(store.sql(f"""
            SELECT d.id, i.candidate, s.data FROM drives d
            LEFT JOIN individual_assessments a ON a.drive_id = d.id
            JOIN drive_invites i ON i.drive_id = d.id LEFT JOIN sessions s ON s.id = i.session_id
            LEFT JOIN training_rounds t ON t.drive_id = d.id
            WHERE d.workspace_id = ? AND t.drive_id IS NULL AND a.drive_id {condition}
        """), (workspace_id,)):
            statuses.setdefault(drive_id, Counter())[status_for(data)] += 1
            if individual:
                candidates[drive_id] = json.loads(encoded_candidate)
    return [{**drive_view(row, statuses.get(row[0], Counter())),
             **({"candidate": candidates.get(row[0], {}).get("name"),
                 "candidate_email": candidates.get(row[0], {}).get("email")} if individual else {})} for row in drives]


class AssessmentInvitation(accounts.Invitation):
    name: str = Field(min_length=1, max_length=80)
    challenge_id: str = Field(min_length=1, max_length=55)


@router.get("/assessments")
def assessments(request: Request):
    user = campaign_reader(request)
    return campaign_list(user["workspace_id"], individual=True)


@router.post("/assessments", status_code=201)
def invite_candidate(payload: AssessmentInvitation, request: Request):
    user = accounts.require(request, admin=True)
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Enter the candidate’s name.")
    challenge = store.workspace_challenges(user["workspace_id"]).get(payload.challenge_id)
    if not challenge or not challenge["published"]:
        raise HTTPException(422, "Choose a published challenge.")
    drive_id = uuid.uuid4().hex
    start = int(time.time())
    end = start + 7 * 86400
    encoded = freeze({challenge["id"]: challenge})
    candidate = {"name": name, "email": payload.email, "department": "", "external_id": ""}
    with store.db() as connection:
        connection.execute(store.sql("INSERT INTO drives (id, workspace_id, name, opens, closes, challenges) VALUES (?, ?, ?, ?, ?, ?)"),
                           (drive_id, user["workspace_id"], challenge["title"], start, end, encoded))
        connection.execute(store.sql("INSERT INTO individual_assessments (drive_id) VALUES (?)"), (drive_id,))
        code = add_invite(connection, drive_id, candidate, challenge["id"])
        if not user["demo"]:
            notifications.schedule_invitation(connection, code, candidate, challenge["title"], start, end, individual=True)
    cache_problem_pool(user["workspace_id"], drive_id, json.loads(encoded))
    return drive_view((drive_id, challenge["title"], start, end, encoded), Counter(invited=1))


def freeze(pool):
    return json.dumps({key: {**task, "scoring_version": rubric.VERSION} for key, task in pool.items()})


def cache_problem_pool(workspace_id, drive_id, pool):
    # A drive's problem pool is frozen at creation. Its ID identifies that snapshot.
    cache.exchange("drive", [workspace_id, drive_id], pool, ttl=86400)


def problem_pool(connection, workspace_id, drive_id):
    # Callers first authorize the invitation or workspace using PostgreSQL.
    cached = cache.exchange("drive", [workspace_id, drive_id])
    if cached is not None:
        return cached
    row = connection.execute(store.sql("SELECT challenges FROM drives WHERE id = ? AND workspace_id = ?"),
                             (drive_id, workspace_id)).fetchone()
    if not row:
        raise HTTPException(404, "Assessment not found.")
    pool = json.loads(row[0])
    cache_problem_pool(workspace_id, drive_id, pool)
    return pool


def add_invite(connection, drive_id, candidate, challenge_id):
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(16))
    connection.execute(store.sql("INSERT INTO drive_invites (code, drive_id, candidate, challenge_id) VALUES (?, ?, ?, ?)"),
                       (code, drive_id, json.dumps(candidate), challenge_id))
    return code


@router.post("/drives", status_code=201)
async def create(request: Request, file: Annotated[UploadFile, File()], name: Annotated[str, Form(max_length=100)],
                 opens: Annotated[datetime, Form()], closes: Annotated[datetime, Form()],
                 challenge_ids: Annotated[list[str], Form()]):
    # DB and workbook work are synchronous. Keep them off the ASGI event loop.
    from starlette.concurrency import run_in_threadpool
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422, "Choose an .xlsx workbook.")
    data = await file.read(MAX_FILE + 1)
    return await run_in_threadpool(create_drive, request, data, name, opens, closes, challenge_ids)


def campaign_plan(workspace_id, name, opens, closes, challenge_ids, *, placement=False):
    name = name.strip()
    if not name:
        raise HTTPException(422, "Enter a drive name.")
    if opens.tzinfo is None or closes.tzinfo is None:
        raise HTTPException(422, "Enter the opening and closing time with a timezone.")
    start, end = int(opens.timestamp()), int(closes.timestamp())
    now = time.time()
    if start < int(now) or start > now + 365 * 86400 or end <= start or end - start > 7 * 86400:
        raise HTTPException(422, "Schedule a future window of up to seven days, within the next year.")
    available = store.workspace_challenges(workspace_id)
    selected = set(challenge_ids)
    if not 1 <= len(selected) <= 20 or any(key not in available or not available[key]["published"] for key in selected):
        raise HTTPException(422, "Choose up to 20 published challenges.")
    pool = {key: available[key] for key in sorted(selected)}
    if not placement and end - start < max(item["minutes"] for item in pool.values()) * 60:
        raise HTTPException(422, "Allow enough time for the longest selected challenge.")
    return name, start, end, pool


def create_drive(request, data, name, opens, closes, challenge_ids):
    user = accounts.require(request, admin=True)
    name, start, end, pool = campaign_plan(user["workspace_id"], name, opens, closes, challenge_ids, placement=True)
    roster = read_roster(data)
    drive_id = uuid.uuid4().hex
    assignments = pick_assignments(pool, len(roster))
    encoded = freeze({key: {**task, "full_duration": True} for key, task in pool.items()})
    with store.db() as connection:
        connection.execute(store.sql("INSERT INTO drives (id, workspace_id, name, opens, closes, challenges) VALUES (?, ?, ?, ?, ?, ?)"),
                           (drive_id, user["workspace_id"], name, start, end, encoded))
        for candidate, challenge_id in zip(roster, assignments):
            code = add_invite(connection, drive_id, candidate, challenge_id)
            if not user["demo"]:
                notifications.schedule_invitation(connection, code, candidate, name, start, end,
                                                  setup_opens=start - SETUP_LEAD if proctoring.enabled() else start)
        if not user["demo"]:
            notifications.schedule_summary(connection, user["workspace_id"], drive_id, name,
                                           end + max(task["minutes"] for task in pool.values()) * 60)
    cache_problem_pool(user["workspace_id"], drive_id, json.loads(encoded))
    return drive_view((drive_id, name, start, end, encoded), Counter(invited=len(roster)))


@router.get("/drives/{drive_id}")
def detail(drive_id: str, request: Request):
    user = accounts.require(request, admin=True)
    with store.db() as connection:
        row = owned_drive(connection, user["workspace_id"], drive_id)
        roster = [{**json.loads(candidate), "code": code_for_display(code), "challenge_id": challenge_id,
                   "session_id": session_id, "status": status_for(data)}
                  for code, candidate, challenge_id, session_id, data in invite_rows(connection, drive_id)]
    roster.sort(key=lambda item: (tuple((len(part.lstrip("0")), part.lstrip("0")) if i % 2 else part
                                         for i, part in enumerate(re.split(r"(\d+)", item["name"].casefold()))),
                                  item["email"]))
    return {**drive_view(row, Counter(row["status"] for row in roster)), "roster": roster}


@router.get("/drives/{drive_id}/invitations.xlsx")
def export(drive_id: str, origin: str, request: Request):
    user = accounts.require(request, admin=True)
    origin = validate_origin(origin)
    with store.db() as connection:
        row = owned_drive(connection, user["workspace_id"], drive_id)
        pool = json.loads(row[4])
        roster = []
        for code, encoded, challenge_id, _, _ in invite_rows(connection, drive_id):
            candidate = json.loads(encoded)
            roster.append([candidate["name"], candidate["email"], candidate["department"], candidate["external_id"],
                           pool[challenge_id]["title"], code_for_display(code), checkin_link(origin, code),
                           datetime.fromtimestamp(row[2], UTC).isoformat(),
                           datetime.fromtimestamp(row[3], UTC).isoformat()])
    roster.sort(key=lambda item: item[0].casefold())
    return workbook_response(["Name", "Email", "Department", "Candidate ID", "Assigned challenge", "Access code", "Check-in link",
                              "Opens (ISO 8601)", "Start before (ISO 8601)" if full_duration(pool) else "Closes (ISO 8601)"], roster, "placement-invitations.xlsx")


class QRInvitation(BaseModel):
    code: str = Field(max_length=40)
    origin: str = Field(max_length=300)


@router.post("/drives/{drive_id}/invitations/qr")
def qr(drive_id: str, payload: QRInvitation, request: Request):
    user = accounts.require(request, admin=True)
    origin = validate_origin(payload.origin)
    value = normalize_code(payload.code)
    with store.db() as connection:
        owned_drive(connection, user["workspace_id"], drive_id)
        found = connection.execute(store.sql("SELECT 1 FROM drive_invites WHERE code = ? AND drive_id = ?"),
                                   (value, drive_id)).fetchone()
    if not found:
        raise HTTPException(404, "Candidate invitation not found.")
    buffer = io.BytesIO()
    qrcode.make(checkin_link(origin, value), box_size=8, border=4).save(buffer, format="PNG")
    return Response(buffer.getvalue(), media_type="image/png")


class CheckIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class Reissue(CheckIn):
    reason: str = Field(min_length=5, max_length=200)


@router.post("/drives/{drive_id}/reissue")
def reissue(drive_id: str, payload: Reissue, request: Request):
    """After identity verification, replace a guest's setup link without adding a seat."""
    user = accounts.require(request, admin=True)
    if len(payload.reason.strip()) < 5:
        raise HTTPException(422, "Enter a reason for replacing this link.")
    with store.db() as connection:
        owned_drive(connection, user["workspace_id"], drive_id)
        code, row = find_invite(connection, payload.code)
        if row[0] != drive_id or row[8] or not row[7]:
            raise HTTPException(404, "Guest check-in not found.")
        data, revision = connection.execute(store.sql("SELECT data, revision FROM sessions WHERE id = ?"),
                                            (row[7],)).fetchone()
        record = json.loads(data)
        if record["stage"] != "setup" or time.time() >= min(row[4], record["deadline"]):
            raise HTTPException(409, "Only an open system check can be transferred.")
        replacement = "".join(secrets.choice(CODE_ALPHABET) for _ in range(16))
        record.update(access=secrets.token_urlsafe(32), checkin_device="unclaimed")
        record["events"].append({"type": "Organizer replaced setup link", "at": time.time(),
                                 "organizer_id": user["id"], "reason": payload.reason.strip()})
        if not connection.execute(store.sql("UPDATE drive_invites SET code = ? WHERE code = ? AND session_id = ?"),
                                  (replacement, code, record["id"])).rowcount or not connection.execute(store.sql(
                "UPDATE sessions SET data = ?, revision = revision + 1 WHERE id = ? AND revision = ?"),
                (json.dumps(record), record["id"], revision)).rowcount:
            raise HTTPException(409, "The check-in changed. Refresh the roster.")
        invite_id = accounts.digest(f"assessment_invite:{code}:{json.loads(row[5])['email']}")
        connection.execute(store.sql("UPDATE email_outbox SET status = 'skipped' WHERE id = ? AND status = 'pending'"),
                           (invite_id,))
    return {"code": code_for_display(replacement)}


def normalize_code(code):
    return re.sub(r"[\s-]", "", code).upper()


def find_invite(connection, raw):
    code = normalize_code(raw)
    if len(code) != 16 or any(char not in CODE_ALPHABET for char in code):
        raise HTTPException(404, "This access code is invalid. Check your invitation and try again.")
    row = connection.execute(store.sql("""
        SELECT d.id, d.workspace_id, d.name, d.opens, d.closes, i.candidate, i.challenge_id, i.session_id,
               t.member_id, m.email, demo.id
        FROM drive_invites i JOIN drives d ON d.id = i.drive_id
        LEFT JOIN training_invites t ON t.code = i.code LEFT JOIN training_members m ON m.id = t.member_id
        LEFT JOIN demo_workspaces demo ON demo.id = d.workspace_id
        WHERE i.code = ? AND demo.id IS NULL
    """), (code,)).fetchone()
    if not row:
        raise HTTPException(404, "This access code is invalid. Check your invitation and try again.")
    return code, row


def training_identity(user, email, demo_workspace):
    # A matching address only identifies the learner once its owner has proved they receive mail there.
    return (user and user["email"] == email and user["email_verified"] and
            (user["workspace_id"] == demo_workspace if user["demo"] else not demo_workspace))


DEVICE_COOKIE = "proofloop_checkin"


def checkin_device(request, response):
    device = request.cookies.get(DEVICE_COOKIE, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", device):
        device = secrets.token_urlsafe(32)
        accounts.set_session_cookie(request, response, DEVICE_COOKIE, device)
    return accounts.digest(device)


def can_resume(record, device, now):
    return (record["challenge"].get("full_duration") and record.get("checkin_device") == device
            and record["stage"] in ("build", "debug") and now < record["deadline"])


@router.post("/check-in")
def check_in(payload: CheckIn, request: Request, response: Response):
    accounts.limit(request, "drive-inspect", 1600, 60)
    with store.db() as connection:
        _, row = find_invite(connection, payload.code)
        device = checkin_device(request, response)
        status = drive_state(row[3], row[4])
        fair = full_duration(problem_pool(connection, row[1], row[0]))
        setup_opens = row[3] - SETUP_LEAD if fair and proctoring.enabled() else row[3]
        resumable = False
        if fair and status == "closed" and row[7]:
            saved = connection.execute(store.sql("SELECT data FROM sessions WHERE id = ?"), (row[7],)).fetchone()
            resumable = bool(saved and can_resume(json.loads(saved[0]), device, time.time()))
    training = row[8] is not None
    user = accounts.current(request) if training else None
    identified = not training or bool(training_identity(user, row[9], row[10]))
    return {"name": row[2], "opens": row[3], "closes": row[4], "status": status,
            "candidate": json.loads(row[5])["name"] if status == "open" and identified else None,
            "started": bool(row[7]) if status == "open" and identified else False,
            "full_duration": fair, "setup_opens": setup_opens, "can_resume": resumable,
            "early_setup": setup_opens <= time.time() < row[3],
            "training": training, "signed_in": bool(user), "can_start": identified,
            "verify_email": bool(training and user and user["email"] == row[9] and not user["email_verified"])}


def redeem(payload, request, response, initialize):
    accounts.limit(request, "drive-redeem", 800, 60)
    user = accounts.current(request)
    with store.db() as connection:
        code, row = find_invite(connection, payload.code)
        drive_id, workspace_id, title, opens, closes, candidate, challenge_id, existing, member_id, email, demo = row
        pool = problem_pool(connection, workspace_id, drive_id)
        fair = full_duration(pool)
        now = time.time()
        if now < opens and not (fair and proctoring.enabled() and now >= opens - SETUP_LEAD):
            raise HTTPException(403, "Check-in has not opened yet.")
        if now >= closes and not (fair and existing):
            raise HTTPException(410, "This placement drive has closed.")
        if member_id:
            if not user:
                raise HTTPException(401, "Sign in with the email your training team used to invite you.")
            if user["email"] == email and not user["email_verified"]:
                raise HTTPException(403, "Confirm your email address before joining this training round.")
            if not training_identity(user, email, demo):
                raise HTTPException(403, "Sign in with the email your training team used to invite you.")
            member = connection.execute(store.sql("""
                UPDATE training_members SET account_id = ?
                WHERE id = ? AND email = ? AND (account_id IS NULL OR account_id = ?) RETURNING id
            """), (user["id"], member_id, email, user["id"])).fetchone()
            if not member:
                raise HTTPException(403, "This training invitation belongs to a different account.")
        device = checkin_device(request, response)
        if not existing:
            challenge = pool[challenge_id]
            record = initialize(challenge, json.loads(candidate)["name"])
            record["scoring_version"] = challenge.get("scoring_version", 1)
            from . import provider_settings
            model, encrypted, *_ = provider_settings.read(connection, workspace_id)
            record.update(ai_workspace=workspace_id, ai_model=model, workspace_key=bool(encrypted))
            previous = connection.execute(store.sql("SELECT original FROM retests WHERE drive_id=?"), (drive_id,)).fetchone()
            if previous:
                record["retest_of"] = previous[0]
            if record.get("proctor"):
                record["deadline"] = closes
                if fair:
                    record["proctor"].update(start_opens=opens, start_closes=closes)
                else:
                    record["proctor"]["window_closes"] = closes
            elif now < opens:
                raise HTTPException(403, "Check-in has not opened yet.")
            elif not fair:
                record.update(deadline=min(record["deadline"], closes), window_closes=closes)
            if not member_id:
                record["checkin_device"] = device
            if member_id:
                record["account_id"] = user["id"]
                record["training_round"] = title
            changed = connection.execute(store.sql("UPDATE drive_invites SET session_id = ? WHERE code = ? AND session_id IS NULL"),
                                         (record["id"], code)).rowcount
            if time.time() >= closes:
                raise HTTPException(410, "This placement drive has closed.")
            if changed:
                store.insert_session(connection, record)
                connection.execute(store.sql("INSERT INTO session_workspaces (session_id, workspace_id, drive_id) VALUES (?, ?, ?)"),
                                   (record["id"], workspace_id, drive_id))
                if member_id:
                    connection.execute(store.sql("INSERT INTO candidate_attempts (session_id, user_id) VALUES (?, ?)"),
                                       (record["id"], user["id"]))
                return record
            existing = connection.execute(store.sql("SELECT session_id FROM drive_invites WHERE code = ?"), (code,)).fetchone()[0]
        saved = connection.execute(store.sql("SELECT data, revision FROM sessions WHERE id = ?"), (existing,)).fetchone()
        record = json.loads(saved[0])
        if now >= closes and not can_resume(record, device, now):
            raise HTTPException(410, "The start window has closed.")
        if record.get("checkin_device") == "unclaimed":
            record["checkin_device"] = device
            if record["stage"] != "setup" or not connection.execute(store.sql("""
                UPDATE sessions SET data = ?, revision = revision + 1 WHERE id = ? AND revision = ?
                AND EXISTS (SELECT 1 FROM drive_invites WHERE code = ? AND session_id = ?)
            """), (json.dumps(record), existing, saved[1], code, existing)).rowcount:
                raise HTTPException(409, "This link changed or was claimed. Check with the organizer.")
            return {**record, "_revision": saved[1] + 1}
    if record.get("checkin_device") and record["checkin_device"] != device:
        raise HTTPException(403, "This invitation has already been claimed. Resume in the original browser or contact your organizer.")
    return {**record, "_revision": saved[1]}


def reinvite(connection, record, user, start):
    workspace = user["workspace_id"]
    row = connection.execute(store.sql("""
        SELECT i.candidate, COALESCE(rt.parent_drive, d.id), t.member_id, c.id, c.name
        FROM drive_invites i JOIN drives d ON d.id=i.drive_id
        LEFT JOIN retests rt ON rt.drive_id=d.id
        LEFT JOIN training_invites t ON t.code=i.code
        LEFT JOIN training_rounds r ON r.drive_id=d.id
        LEFT JOIN training_cohorts c ON c.id=r.cohort_id AND c.workspace_id=d.workspace_id
        WHERE i.session_id=? AND d.workspace_id=?
    """), (record["id"], workspace)).fetchone()
    if not row:
        raise HTTPException(409, "The original invitation could not be located.")
    raw, parent, member, cohort, group = row
    candidate = json.loads(raw)
    challenge = {key: value for key, value in record["challenge"].items() if key != "full_duration"}
    drive_id = record["decision"]["replacement"]
    title = "Retest · " + challenge["title"]
    end = start + 7 * 86400
    connection.execute(store.sql("INSERT INTO drives (id, workspace_id, name, opens, closes, challenges) VALUES (?, ?, ?, ?, ?, ?)"),
                       (drive_id, workspace, title, start, end, json.dumps({challenge["id"]: challenge})))
    connection.execute(store.sql("INSERT INTO retests (drive_id, original, parent_drive) VALUES (?, ?, ?)"),
                       (drive_id, record["id"], parent))
    code = add_invite(connection, drive_id, candidate, challenge["id"])
    if member:
        connection.execute(store.sql("INSERT INTO training_rounds (drive_id, cohort_id) VALUES (?, ?)"), (drive_id, cohort))
        connection.execute(store.sql("INSERT INTO training_invites (code, member_id) VALUES (?, ?)"), (code, member))
    else:
        connection.execute(store.sql("INSERT INTO individual_assessments (drive_id) VALUES (?)"), (drive_id,))
    if not user["demo"]:
        notifications.schedule_invitation(connection, code, candidate, title, start, end, individual=not member, cohort=group)
