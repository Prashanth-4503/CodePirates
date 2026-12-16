"""Recurring training rounds for a private workspace roster."""
import io
import json
import time
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from pydantic import BaseModel, Field

from . import accounts, drives, grading, notifications, store

router = APIRouter(prefix="/v1/training")


def staff_account(request):
    user = accounts.require(request)
    if user["role"] not in ("admin", "evaluator"):
        raise HTTPException(403, "Only workspace staff can review training cohorts.")
    return user


def owned_cohort(connection, workspace_id, cohort_id, lock=False):
    query = """
        UPDATE training_cohorts SET name = name WHERE workspace_id = ? AND id = ?
        RETURNING id, name, created
    """ if lock else "SELECT id, name, created FROM training_cohorts WHERE workspace_id = ? AND id = ?"
    row = connection.execute(store.sql(query), (workspace_id, cohort_id)).fetchone()
    if not row:
        raise HTTPException(404, "Training cohort not found.")
    return dict(zip(("id", "name", "created"), row))


@router.get("/template.xlsx")
def roster_template(request: Request):
    accounts.require(request, admin=True)
    return drives.workbook_response(["Name", "Email", "Department", "Employee ID"],
                                    [["Jordan Ellis", "jordan@example.com", "Engineering", "E-101"]],
                                    "training-roster.xlsx", sheet_name="Learners")


@router.get("")
def cohorts(request: Request):
    user = staff_account(request)
    with store.db() as connection:
        rows = connection.execute(store.sql("""
            SELECT c.id, c.name, c.created,
                   (SELECT COUNT(*) FROM training_members m WHERE m.cohort_id = c.id),
                   (SELECT COUNT(*) FROM training_rounds t WHERE t.cohort_id = c.id)
            FROM training_cohorts c WHERE c.workspace_id = ? ORDER BY c.created DESC, c.id
        """), (user["workspace_id"],))
        return [dict(id=key, name=name, created=created, learners=learners, rounds=rounds)
                for key, name, created, learners, rounds in rows]


@router.post("", status_code=201)
def create_cohort(request: Request, file: Annotated[UploadFile, File()], name: Annotated[str, Form(max_length=100)],
                  target: Annotated[str | None, Form(max_length=64)] = None):
    user = accounts.require(request, admin=True)
    name = " ".join(name.split())
    if not name:
        raise HTTPException(422, "Enter a cohort name.")
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422, "Choose an .xlsx workbook.")
    roster = drives.read_roster(file.file.read(drives.MAX_FILE + 1))
    workspace = user["workspace_id"]
    with store.db() as connection:
        # Serialize lookup and creation even when two uploads create the first cohort.
        connection.execute(store.sql("UPDATE workspaces SET name = name WHERE id = ?"), (workspace,))
        existing = connection.execute(store.sql("""
            SELECT id, name, created FROM training_cohorts
            WHERE workspace_id = ? ORDER BY created, id
        """), (workspace,)).fetchall()
        matches = [row for row in existing if " ".join(row[1].split()).casefold() == name.casefold()]
        if target:
            matches = [row for row in matches if row[0] == target]
            if not matches:
                raise HTTPException(409, "The selected cohort changed. Refresh and try again.")
        if len(matches) > 1:
            raise HTTPException(409, "Several cohorts already have this name. Select one and use Add learners.")
        if matches:
            key, name, created = matches[0]
            owned_cohort(connection, workspace, key, lock=True)
        else:
            key, created = uuid.uuid4().hex, int(time.time())
            connection.execute(store.sql("INSERT INTO training_cohorts (id, workspace_id, name, created) VALUES (?, ?, ?, ?)"),
                               (key, workspace, name, created))
        members = connection.execute(store.sql(
            "SELECT email, external_id FROM training_members WHERE cohort_id = ?"
        ), (key,)).fetchall()
        by_email = {email.casefold(): employee.casefold() for email, employee in members}
        by_id = {employee.casefold(): email.casefold() for email, employee in members if employee}
        additions = []
        for row in roster:
            email, employee = row["email"].casefold(), row["external_id"].casefold()
            if employee and (by_id.get(employee, email) != email or by_email.get(email) not in (None, "", employee)):
                raise HTTPException(409, f"Employee ID conflict for {email}. Correct the roster and upload again.")
            if email not in by_email:
                additions.append((uuid.uuid4().hex, key, row["name"], row["email"], row["department"], row["external_id"]))
        total = len(members) + len(additions)
        if total > drives.MAX_ROSTER:
            raise HTTPException(422, f"A cohort can contain at most {drives.MAX_ROSTER} learners.")
        if additions:
            with closing(connection.cursor()) as cursor:
                cursor.executemany(store.sql("""
                    INSERT INTO training_members (id, cohort_id, name, email, department, external_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                """), additions)
        rounds = connection.execute(store.sql(
            "SELECT COUNT(*) FROM training_rounds WHERE cohort_id = ?"
        ), (key,)).fetchone()[0]
    return dict(id=key, name=name, created=created, learners=total, rounds=rounds,
                merged=bool(matches), added=len(additions), skipped=len(roster) - len(additions))


class RoundPlan(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    opens: datetime
    closes: datetime
    challenge_id: str = Field(min_length=1, max_length=55)


@router.post("/{cohort_id}/rounds", status_code=201)
def schedule_round(cohort_id: str, payload: RoundPlan, request: Request):
    user = accounts.require(request, admin=True)
    workspace = user["workspace_id"]
    if not payload.name.strip():
        raise HTTPException(422, "Enter a round name.")
    if payload.opens.utcoffset() is None or payload.closes.utcoffset() is None:
        raise HTTPException(422, "Include the time zone for both dates.")
    if payload.closes <= payload.opens:
        raise HTTPException(422, "The closing time must be after the opening time.")
    name, opens, closes, pool = drives.campaign_plan(workspace, payload.name, payload.opens, payload.closes, [payload.challenge_id])
    drive_id, encoded = uuid.uuid4().hex, drives.freeze(pool)
    with store.db() as connection:
        cohort = owned_cohort(connection, workspace, cohort_id, lock=True)
        if opens <= time.time():
            raise HTTPException(422, "Choose a future opening time.")
        if connection.execute(store.sql("""
            SELECT 1 FROM training_rounds t JOIN drives d ON d.id = t.drive_id
            WHERE t.cohort_id = ? AND d.name = ? AND d.opens = ? AND d.closes = ?
        """), (cohort_id, name, opens, closes)).fetchone():
            raise HTTPException(409, "This round is already scheduled. Refresh to see it.")
        members = connection.execute(store.sql("""
            SELECT id, name, email, department, external_id FROM training_members WHERE cohort_id = ?
        """), (cohort_id,)).fetchall()
        connection.execute(store.sql("INSERT INTO drives (id, workspace_id, name, opens, closes, challenges) VALUES (?, ?, ?, ?, ?, ?)"),
                           (drive_id, workspace, name, opens, closes, encoded))
        connection.execute(store.sql("INSERT INTO training_rounds (drive_id, cohort_id) VALUES (?, ?)"), (drive_id, cohort_id))
        queued = notices = 0
        advance = opens - 900 > time.time()
        for member_id, learner_name, email, department, external_id in members:
            person = dict(name=learner_name, email=email, department=department, external_id=external_id)
            code = drives.add_invite(connection, drive_id, person, payload.challenge_id)
            connection.execute(store.sql("INSERT INTO training_invites (code, member_id) VALUES (?, ?)"), (code, member_id))
            if not user["demo"]:
                queued += notifications.schedule_invitation(connection, code, person, name, opens, closes, cohort=cohort["name"])
                if advance:
                    notices += notifications.enqueue(connection, "training_scheduled", code, email, {
                        "name": learner_name, "assessment": name, "cohort": cohort["name"],
                        "opens": opens, "closes": closes,
                    }, expires=opens - 900)
        if not user["demo"]:
            notifications.schedule_summary(connection, workspace, drive_id, name, closes, cohort=cohort["name"])
    drives.cache_problem_pool(workspace, drive_id, json.loads(encoded))
    result = drives.drive_view((drive_id, name, opens, closes, encoded), Counter(invited=len(members)))
    return {**result, "queued": queued, "notices": notices, "advance": advance}


def round_result(data):
    status = drives.status_for(data)
    record = json.loads(data) if data else None
    result = dict(status=status, score=None, tokens=None, debug_pass=None, model=None)
    if not record or status in ("rejected", "retest", "disqualified"):
        return result
    if (record.get("operation") or {}).get("kind") == "submit":
        return {**result, "status": "grading"}
    automatic = record["stage"] == "expired" and record.get("completion_reason") == "time_limit"
    if record["stage"] != "complete" and not automatic:
        return result
    if (record.get("last_submission") or {}).get("error"):
        return {**result, "status": "grading_error"}
    if grading.review_required(record):
        return {**result, "status": "review"}
    debug = record.get("debug_results") or []
    return dict(status="auto_submitted" if automatic else "complete",
                score=grading.score(record)["total"], tokens=grading.tokens(record),
                debug_pass=bool(debug) and all(case["passed"] for case in debug),
                model=record.get("ai_model"))


def progress_comparison(rounds, learners):
    """Use the same two rounds for every learner. Keep nonparticipants in the coverage counts."""
    closed = [r for r in rounds if r["status"] == "closed" and not r["retest"]]
    if len(closed) < 2:
        return None
    first, last = closed[0], closed[-1]
    warning = None
    if first["closes"] > last["opens"]:
        warning = "Round windows overlap. Schedule the follow-up after the baseline closes."
    elif first["challenges"] != last["challenges"]:
        warning = "Challenge, version, budget, duration or scoring rules changed. Repeat the same assessment for a direct comparison."
    pairs = []
    changed_model = 0
    for person in learners:
        results = {row["round_id"]: row for row in person["results"] if row["score"] is not None}
        a, b = results.get(first["id"]), results.get(last["id"])
        person["change"] = None
        if not (a and b):
            continue
        if a["model"] != b["model"]:
            changed_model += 1
            continue
        pairs.append((a, b))
        if not warning:
            person["change"] = round(b["score"] - a["score"], 2)

    def summary(day, index):
        def average(key, scale=1):
            return round(scale * sum(pair[index][key] for pair in pairs) / len(pairs), 2) if pairs else None

        return dict(round_id=day["id"], name=day["name"], invited=day["count"], finalized=day["finalized"],
                    score=average("score"), debug_rate=average("debug_pass", 100), tokens=average("tokens"))

    baseline, latest = summary(first, 0), summary(last, 1)
    delta = None
    if pairs and not warning:
        delta = {key: round(latest[key] - baseline[key], 2) for key in ("score", "debug_rate", "tokens")}
    return dict(baseline=baseline, latest=latest, matched=len(pairs), changed_model=changed_model,
                warning=warning, delta=delta)


def overview(workspace_id, cohort_id):
    with store.db() as connection:
        cohort = owned_cohort(connection, workspace_id, cohort_id)
        learners = {key: dict(id=key, name=name, email=email, department=department, employee_id=external_id, results=[])
                    for key, name, email, department, external_id in connection.execute(store.sql("""
                        SELECT id, name, email, department, external_id FROM training_members
                        WHERE cohort_id = ? ORDER BY name, id
                    """), (cohort_id,))}
        rounds = {}
        for row in connection.execute(store.sql("""
            SELECT d.id, d.name, d.opens, d.closes, d.challenges, rt.drive_id FROM training_rounds t
            JOIN drives d ON d.id = t.drive_id LEFT JOIN retests rt ON rt.drive_id = d.id
            WHERE t.cohort_id = ? AND d.workspace_id = ? ORDER BY d.opens, d.id
        """), (cohort_id, workspace_id)):
            day = drives.drive_view(row[:5], Counter())
            day.update(retest=row[5] is not None, finalized=0)
            snapshot = json.loads(row[4])
            for challenge in day["challenges"]:
                frozen = snapshot[challenge["id"]]
                challenge.update({k: frozen.get(k) for k in ("version", "minutes", "budget", "scoring_version")})
            rounds[row[0]] = day
        mail = {}
        for member_id, drive_id, session_id, data, code in connection.execute(store.sql("""
            SELECT m.id, d.id, i.session_id, s.data, i.code FROM training_rounds t
            JOIN drives d ON d.id = t.drive_id
            JOIN drive_invites i ON i.drive_id = d.id JOIN training_invites f ON f.code = i.code
            JOIN training_members m ON m.id = f.member_id AND m.cohort_id = t.cohort_id
            LEFT JOIN sessions s ON s.id = i.session_id
            WHERE t.cohort_id = ? AND d.workspace_id = ? ORDER BY d.opens, d.id
        """), (cohort_id, workspace_id)):
            for kind in ("assessment_invite", "training_scheduled"):
                mail[notifications.mail_id(kind, code, learners[member_id]["email"])] = (drive_id, kind)
            result = round_result(data)
            day = rounds[drive_id]
            if result["status"] == "invited" and day["status"] == "closed":
                result["status"] = "absent"
            day["count"] += 1
            day["started"] += result["status"] not in ("invited", "absent", "setup")
            day["completed"] += result["status"] in ("complete", "auto_submitted", "review")
            day["finalized"] += result["score"] is not None
            learners[member_id]["results"].append(dict(round_id=drive_id, session_id=session_id, **result))
        ids = list(mail)
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            for key, status in connection.execute(store.sql(
                f"SELECT id, status FROM email_outbox WHERE id IN ({placeholders})"
            ), batch):
                day_id, kind = mail[key]
                rounds[day_id].setdefault("mail", {}).setdefault(kind, Counter())[status] += 1
    comparison = progress_comparison(rounds.values(), learners.values())
    return {**cohort, "learners": list(learners.values()), "rounds": list(rounds.values()), "comparison": comparison}


@router.get("/{cohort_id}")
def detail(cohort_id: str, request: Request):
    return overview(staff_account(request)["workspace_id"], cohort_id)


@router.get("/{cohort_id}/progress.xlsx")
def export_progress(cohort_id: str, request: Request):
    report = overview(staff_account(request)["workspace_id"], cohort_id)
    rounds = {row["id"]: row for row in report["rounds"]}
    workbook = Workbook()
    details = workbook.active
    details.title = "Training progress"
    details.append(["Learner", "Email", "Department", "Employee ID", "Round", "Status", "Score", "Tokens",
                    "Full debug pass", "Model", "Retest", "Round ID"])
    for learner in report["learners"]:
        for result in learner["results"]:
            day = rounds[result["round_id"]]
            details.append([learner["name"], learner["email"], learner["department"], learner["employee_id"],
                            day["name"], result["status"], result["score"], result["tokens"], result["debug_pass"],
                            result["model"], day["retest"], day["id"]])
    comparison = report["comparison"]
    if comparison:
        sheet = workbook.create_sheet("Cohort comparison")
        a, b = comparison["baseline"], comparison["latest"]
        sheet.append(["Metric", "Baseline", "Latest closed round", "Change"])
        sheet.append(["Round", a["name"], b["name"]])
        sheet.append(["Round ID", a["round_id"], b["round_id"]])
        for key, name in (("invited", "Invited"), ("finalized", "Final results"), ("score", "Mean score / 100"),
                          ("debug_rate", "Full debug pass % (change in percentage points)"), ("tokens", "Mean tokens")):
            sheet.append([name, a[key], b[key], (comparison["delta"] or {}).get(key)])
        sheet.append(["Matched learners", comparison["matched"]])
        sheet.append(["Excluded due to model changes", comparison["changed_model"]])
        sheet.append(["Means and pass rates use paired final results only."])
        sheet.append(["Retests excluded. Missing the debug round counts as no pass."])
        if comparison["warning"]:
            sheet.append(["Comparability", comparison["warning"]])
    for sheet in workbook:
        sheet.freeze_panes = "B2"
        for column in sheet.columns:
            header = column[0]
            header.fill = PatternFill("solid", fgColor="363AC7")
            header.font = Font(color="FFFFFF", bold=True)
            sheet.column_dimensions[header.column_letter].width = min(65, max(16, max(len(str(c.value or "")) for c in column) + 3))
            for cell in column:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
    details.auto_filter.ref = details.dimensions
    output = io.BytesIO()
    workbook.save(output)
    return Response(output.getvalue(), media_type=drives.XLSX,
                    headers={"Content-Disposition": 'attachment; filename="training-progress.xlsx"'})


def learner_rounds(user_id):
    with store.db() as connection:
        rows = connection.execute(store.sql("""
            SELECT i.code, c.name, w.name, d.name, d.opens, d.closes, i.session_id, s.data
            FROM training_members m JOIN training_cohorts c ON c.id = m.cohort_id
            JOIN workspaces w ON w.id = c.workspace_id
            JOIN training_invites f ON f.member_id = m.id JOIN drive_invites i ON i.code = f.code
            JOIN drives d ON d.id = i.drive_id LEFT JOIN sessions s ON s.id = i.session_id
            WHERE m.account_id = ? ORDER BY d.opens DESC, d.id
        """), (user_id,))
        return [dict(code=drives.code_for_display(code), cohort=cohort, organization=organization, name=name, opens=opens, closes=closes,
                     window=drives.drive_state(opens, closes), session_id=session_id, status=drives.status_for(data))
                for code, cohort, organization, name, opens, closes, session_id, data in rows]
