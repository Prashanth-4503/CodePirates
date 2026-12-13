"""Recurring training rounds for a private workspace roster."""
import json
import time
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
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
def create_cohort(request: Request, file: Annotated[UploadFile, File()], name: Annotated[str, Form(max_length=100)]):
    user = accounts.require(request, admin=True)
    name = name.strip()
    if not name:
        raise HTTPException(422, "Enter a cohort name.")
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422, "Choose an .xlsx workbook.")
    roster = drives.read_roster(file.file.read(drives.MAX_FILE + 1))
    key, created = uuid.uuid4().hex, int(time.time())
    with store.db() as connection:
        connection.execute(store.sql("INSERT INTO training_cohorts (id, workspace_id, name, created) VALUES (?, ?, ?, ?)"),
                           (key, user["workspace_id"], name, created))
        with closing(connection.cursor()) as cursor:
            cursor.executemany(store.sql("""
                INSERT INTO training_members (id, cohort_id, name, email, department, external_id)
                VALUES (?, ?, ?, ?, ?, ?)
            """), [(uuid.uuid4().hex, key, row["name"], row["email"], row["department"], row["external_id"])
                   for row in roster])
    return dict(id=key, name=name, created=created, learners=len(roster), rounds=0)


class RoundPlan(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    opens: datetime
    closes: datetime
    challenge_id: str = Field(min_length=1, max_length=55)


@router.post("/{cohort_id}/rounds", status_code=201)
def schedule_round(cohort_id: str, payload: RoundPlan, request: Request):
    user = accounts.require(request, admin=True)
    workspace = user["workspace_id"]
    name, opens, closes, pool = drives.campaign_plan(workspace, payload.name, payload.opens, payload.closes, [payload.challenge_id])
    drive_id, encoded = uuid.uuid4().hex, drives.freeze(pool)
    with store.db() as connection:
        cohort = owned_cohort(connection, workspace, cohort_id, lock=True)
        members = connection.execute(store.sql("""
            SELECT id, name, email, department, external_id FROM training_members WHERE cohort_id = ?
        """), (cohort_id,)).fetchall()
        connection.execute(store.sql("INSERT INTO drives (id, workspace_id, name, opens, closes, challenges) VALUES (?, ?, ?, ?, ?, ?)"),
                           (drive_id, workspace, name, opens, closes, encoded))
        connection.execute(store.sql("INSERT INTO training_rounds (drive_id, cohort_id) VALUES (?, ?)"), (drive_id, cohort_id))
        for member_id, learner_name, email, department, external_id in members:
            person = dict(name=learner_name, email=email, department=department, external_id=external_id)
            code = drives.add_invite(connection, drive_id, person, payload.challenge_id)
            connection.execute(store.sql("INSERT INTO training_invites (code, member_id) VALUES (?, ?)"), (code, member_id))
            if not user["demo"]:
                notifications.schedule_invitation(connection, code, person, name, opens, closes, cohort=cohort["name"])
        if not user["demo"]:
            notifications.schedule_summary(connection, workspace, drive_id, name, closes, cohort=cohort["name"])
    return drives.drive_view((drive_id, name, opens, closes, encoded), Counter(invited=len(members)))


def overview(workspace_id, cohort_id):
    with store.db() as connection:
        cohort = owned_cohort(connection, workspace_id, cohort_id)
        learners = {key: dict(id=key, name=name, email=email, department=department, employee_id=external_id, results=[])
                    for key, name, email, department, external_id in connection.execute(store.sql("""
                        SELECT id, name, email, department, external_id FROM training_members
                        WHERE cohort_id = ? ORDER BY name, id
                    """), (cohort_id,))}
        rounds = {row[0]: drives.drive_view(row, Counter()) for row in connection.execute(store.sql("""
            SELECT d.id, d.name, d.opens, d.closes, d.challenges FROM training_rounds t
            JOIN drives d ON d.id = t.drive_id WHERE t.cohort_id = ? AND d.workspace_id = ?
            ORDER BY d.opens, d.id
        """), (cohort_id, workspace_id))}
        for member_id, drive_id, session_id, data in connection.execute(store.sql("""
            SELECT m.id, d.id, i.session_id, s.data FROM training_rounds t
            JOIN drives d ON d.id = t.drive_id
            JOIN drive_invites i ON i.drive_id = d.id JOIN training_invites f ON f.code = i.code
            JOIN training_members m ON m.id = f.member_id AND m.cohort_id = t.cohort_id
            LEFT JOIN sessions s ON s.id = i.session_id
            WHERE t.cohort_id = ? AND d.workspace_id = ? ORDER BY d.opens, d.id
        """), (cohort_id, workspace_id)):
            status = drives.status_for(data)
            completed = json.loads(data) if status == "complete" else None
            score = grading.score(completed)["total"] if completed and not grading.review_required(completed) else None
            usage = grading.tokens(completed) if completed else None
            day = rounds[drive_id]
            if status == "invited" and day["status"] == "closed":
                status = "absent"
            day["count"] += 1
            day["started"] += status not in ("invited", "absent")
            day["completed"] += status == "complete"
            learners[member_id]["results"].append(dict(round_id=drive_id, session_id=session_id, status=status,
                                                       score=score, tokens=usage))
    return {**cohort, "learners": list(learners.values()), "rounds": list(rounds.values())}


@router.get("/{cohort_id}")
def detail(cohort_id: str, request: Request):
    return overview(staff_account(request)["workspace_id"], cohort_id)


@router.get("/{cohort_id}/progress.xlsx")
def export_progress(cohort_id: str, request: Request):
    report = overview(staff_account(request)["workspace_id"], cohort_id)
    rounds = {row["id"]: row["name"] for row in report["rounds"]}
    rows = []
    for learner in report["learners"]:
        for result in learner["results"]:
            rows.append([learner["name"], learner["email"], learner["department"], learner["employee_id"],
                         rounds[result["round_id"]], result["status"], result["score"], result["tokens"]])
    return drives.workbook_response(["Learner", "Email", "Department", "Employee ID", "Round", "Status", "Score", "Tokens"],
                                    rows, "training-progress.xlsx", sheet_name="Training progress")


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
