"""Transactional delivery for account, assessment, and placement events."""

import asyncio
import base64
import hashlib
import html
import io
import json
import logging
import os
import secrets
import time
from collections import Counter
from datetime import datetime, timezone
from email.utils import parseaddr
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import qrcode

from . import staff, store

RESEND_URL = "https://api.resend.com/emails"
BREVO_URL = "https://api.brevo.com/v3/smtp/email"
logger = logging.getLogger(__name__)


def app_origin():
    origin = os.environ.get("PROOFLOOP_APP_ORIGIN", "http://localhost:3000").rstrip("/")
    url = urlsplit(origin)
    if (url.path or url.query or url.fragment or url.username or url.password or not url.hostname
            or not (url.scheme == "https" or url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1"))):
        raise RuntimeError("Set PROOFLOOP_APP_ORIGIN to the canonical site origin.")
    return origin


def mail_provider():
    if os.getenv("BREVO_API_KEY") and "@" in parseaddr(os.getenv("BREVO_FROM", ""))[1]:
        return "brevo"
    return "resend" if os.getenv("RESEND_API_KEY") and os.getenv("RESEND_FROM") else None


def mail_mode():
    if mail_provider() == "brevo":
        return "live"
    sender = os.environ.get("RESEND_FROM", "")
    if not sender or not os.environ.get("RESEND_API_KEY"):
        return "disabled"
    if sender.rstrip(">").casefold().endswith("@resend.dev"):
        return "test" if os.environ.get("RESEND_TEST_RECIPIENT") else "disabled"
    return "live"


def mail_id(kind, event, recipient):
    return hashlib.sha256(f"{kind}:{event}:{recipient}".encode()).hexdigest()


def enqueue(connection, kind, event, recipient, data, due=None, expires=None):
    if mail_mode() == "disabled" or not recipient:
        return False
    if mail_mode() == "test" and recipient.casefold() != os.environ["RESEND_TEST_RECIPIENT"].casefold():
        return False
    now = int(time.time())
    key = mail_id(kind, event, recipient)
    return bool(connection.execute(store.sql("""
        INSERT INTO email_outbox (id, kind, recipient, data, available_at, expires)
        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING
    """), (key, kind, recipient, json.dumps(data), now if due is None else int(due), expires)).rowcount)


def schedule_invitation(connection, code, candidate, drive_name, opens, closes, individual=False, cohort=None, setup_opens=None):
    details = {"name": candidate["name"], "assessment": drive_name, "code": code,
               "opens": opens, "closes": closes, "individual": individual, "cohort": cohort}
    if setup_opens is not None:
        details["setup_opens"] = setup_opens
    queued = enqueue(connection, "assessment_invite", code, candidate["email"], details,
                     due=max(time.time(), opens - 900), expires=closes)
    if cohort and closes - opens >= 7200:
        reminder = closes - min(86400, (closes - opens) // 4)
        enqueue(connection, "training_reminder", code, candidate["email"], details, due=reminder, expires=closes)
    return queued


def schedule_summary(connection, workspace_id, drive_id, drive_name, due, cohort=None):
    data = {"drive_id": drive_id, "workspace_id": workspace_id, "assessment": drive_name, "cohort": cohort}
    for (email,) in connection.execute(store.sql("""
        SELECT u.email FROM users u JOIN staff_grants g ON g.user_id = u.id AND g.workspace_id = u.workspace_id
        WHERE u.workspace_id = ?
    """), (workspace_id,)):
        enqueue(connection, "evaluator_summary", drive_id, email, data, due=due)


def schedule_phone_review(connection, record):
    if record.get("synthetic") or mail_mode() == "disabled":
        return
    scope = connection.execute(store.sql("""
        SELECT s.workspace_id, s.drive_id FROM session_workspaces s
        LEFT JOIN demo_workspaces demo ON demo.id = s.workspace_id
        WHERE s.session_id = ? AND s.drive_id <> '' AND demo.id IS NULL
    """), (record["id"],)).fetchone()
    if not scope:
        return
    workspace_id, drive_id = scope
    members = connection.execute(store.sql("""
        SELECT u.email, g.role FROM users u
        JOIN staff_grants g ON g.user_id = u.id AND g.workspace_id = u.workspace_id
        WHERE u.workspace_id = ? AND g.role IN ('admin', 'evaluator')
    """), (workspace_id,)).fetchall()
    recipients = [email for email, role in members if role == "evaluator"] or [email for email, _ in members]
    data = {"workspace_id": workspace_id, "drive_id": drive_id}
    for email in recipients:
        enqueue(connection, "phone_review", f"{drive_id}:{int(time.time()) // 300}", email, data)


def assessment_finished(connection, record):
    if record.get("synthetic") or mail_mode() == "disabled":
        return
    invitation = connection.execute(store.sql("""
        SELECT i.candidate, d.id, d.name, d.workspace_id, a.drive_id
        FROM drive_invites i JOIN drives d ON d.id = i.drive_id
        LEFT JOIN individual_assessments a ON a.drive_id = d.id
        LEFT JOIN demo_workspaces demo ON demo.id = d.workspace_id
        WHERE i.session_id = ? AND demo.id IS NULL
    """), (record["id"],)).fetchone()
    data = {"assessment": record["challenge"]["title"], "expired": record["stage"] == "expired",
            "disqualified": record["stage"] == "disqualified"}
    if invitation:
        candidate, drive_id, drive_name, workspace_id, individual = invitation
        contact = json.loads(candidate)
        training = record.get("training_round")
        enqueue(connection, "candidate_complete", record["id"], contact["email"], {
            **data, "name": contact["name"], "training": bool(training), "account": bool(training),
            **({"assessment": training} if training else {}),
        })
        if individual:
            schedule_summary(connection, workspace_id, drive_id, drive_name, time.time())
        return
    contact = connection.execute(store.sql("""
        SELECT u.name, u.email FROM candidate_attempts a JOIN users u ON u.id = a.user_id
        LEFT JOIN demo_workspaces demo ON demo.id = u.workspace_id
        WHERE a.session_id = ? AND demo.id IS NULL
    """), (record["id"],)).fetchone()
    if contact:
        name, email = contact
        enqueue(connection, "candidate_complete", record["id"], email, {**data, "name": name, "account": True})


def schedule_time(value):
    try:
        zone = ZoneInfo(os.environ.get("PROOFLOOP_EMAIL_TIMEZONE", "Asia/Kolkata"))
    except ZoneInfoNotFoundError:
        zone = timezone.utc
    return datetime.fromtimestamp(value, tz=zone).strftime("%d %b %Y at %H:%M %Z")


def qr_attachment(url):
    buffer = io.BytesIO()
    qrcode.make(url, box_size=7, border=4).save(buffer, format="PNG")
    return {"filename": "proofloop-check-in.png", "content": base64.b64encode(buffer.getvalue()).decode(),
            "content_id": "proofloop-check-in"}


def message(kind, data):
    origin = app_origin()
    name = data.get("name", "")
    assessment = data.get("assessment", "")
    details = []
    attachment = None
    if kind == "welcome":
        # Generic on purpose: anyone can type a name, so account mail must not carry it.
        subject, tag, title = "Welcome to ProofLoop", "Your account", "Welcome to ProofLoop"
        intro = "Your ProofLoop account is ready. Open your workspace to get started."
        link, action = origin + "/workspace", "Open your workspace"
    elif kind == "verify_email":
        subject, tag, title = "Confirm your ProofLoop email", "Account security", "Confirm your email"
        intro = ("Someone created a ProofLoop account with this address. Confirm it and set your password to finish setting up. "
                 "This link expires in 24 hours. If this wasn’t you, you can ignore this email.")
        link = origin + "/verify-email#token=" + quote(data["token"], safe="")
        action = "Confirm email"
    elif kind in ("team_invite", "admin_invite"):
        admin = kind == "admin_invite"
        subject = "Set up your ProofLoop workspace" if admin else "You’re invited to review assessments"
        tag, title = "Team invitation", f"Join {data['workspace']}"
        intro = ("ProofLoop invited you to administer this workspace. After signing in, you can invite trainers and set up assessments."
                 if admin else f"{name} invited you to join the workspace as an evaluator.")
        link = origin + "/sign-up#invite=" + quote(data["token"], safe="")
        action = "Accept invitation"
        details = [("Accept by", schedule_time(data["expires"]))]
    elif kind == "password_reset":
        subject, tag, title = "Reset your ProofLoop password", "Account security", "Choose a new password"
        intro = "This link expires in 30 minutes. If you didn’t ask for a reset, you can ignore this email."
        link = origin + "/reset-password#token=" + quote(data["token"], safe="")
        action = "Reset password"
    elif kind == "training_scheduled":
        subject, tag, title = f"Training scheduled · {assessment}", "Training cohort", assessment
        intro = (f"Hi {name}, your training round for {data['cohort']} is scheduled. "
                 "We’ll email your private check-in link and QR code about 15 minutes before it opens. "
                 "Use this email address to sign in or create your candidate account.")
        link, action = origin + "/sign-in", "Sign in to ProofLoop"
        details = [("Opens", schedule_time(data["opens"])), ("Closes", schedule_time(data["closes"]))]
    elif kind in ("assessment_invite", "training_reminder"):
        cohort = data.get("cohort")
        subject, tag, title = f"Your ProofLoop check-in · {assessment}", "Assessment invitation", assessment
        intro = f"Hi {name}, here’s your private check-in. Open the link or scan the QR code during the time window below."
        if cohort:
            tag = "Training cohort"
            if kind == "training_reminder":
                subject = f"Training reminder · {assessment}"
                intro = f"Hi {name}, there’s still time to submit your round for {cohort}. Sign in with the invited email to continue."
            else:
                intro = f"Hi {name}, your round for {cohort} is scheduled. Sign in with the email this invitation was sent to."
        link = origin + "/join#code=" + quote(data["code"], safe="")
        action = "Open training check-in" if cohort else "Open candidate check-in"
        details = [("Opens", schedule_time(data["opens"])), ("Closes", schedule_time(data["closes"])),
                   ("Access code", data["code"])]
        if "setup_opens" in data:
            intro = (f"Hi {name}, use your exam computer and stay in the same browser. "
                     "Start during the window below to get the full assessment time, even if you finish after it closes.")
            details = [("Assessment opens", schedule_time(data["opens"])), ("Start before", schedule_time(data["closes"])),
                       ("Access code", data["code"])]
            if data["setup_opens"] < data["opens"]:
                details.insert(0, ("System check", schedule_time(data["setup_opens"])))
        attachment = qr_attachment(link)
    elif kind == "candidate_complete":
        ended = data["expired"]
        subject = "Your assessment window has ended" if ended else "Your assessment was submitted"
        tag, title = "Assessment update", subject
        reviewers = "training team" if data.get("training") else "assessment team"
        intro = (f"Hi {name}, time ran out on {assessment}. We saved your last applied revision for your {reviewers}."
                 if ended else f"Hi {name}, we received your submission for {assessment}. Your {reviewers} can now review it.")
        if data.get("disqualified"):
            subject = title = "Your proctored assessment ended"
            intro = f"Hi {name}, your {assessment} attempt ended after reaching an integrity limit. Contact your {reviewers} if you need a review."
        link, action = (origin + "/workspace", "Open your workspace") if data.get("account") else (None, None)
    elif kind == "evaluator_summary":
        subject, tag, title = f"Assessment summary · {assessment}", "Evaluator update", assessment
        intro = "The assessment window has ended or the individual submission is ready for review."
        if data.get("cohort"):
            subject = f"Training round summary · {assessment}"
            intro = f"The round for {data['cohort']} has closed. Review the submitted assessments in your workspace."
        counts = data["counts"]
        details = [("Invited", str(counts["invited"])), ("Submitted", str(counts["complete"])),
                   ("Timed out", str(counts["expired"])), ("Didn’t start", str(counts["absent"]))]
        if counts.get("disqualified"):
            details.append(("Disqualified", str(counts["disqualified"])))
        link, action = origin + "/workspace", "Review scorecards"
    elif kind == "pilot_request":
        subject, tag, title = "New ProofLoop demo request", "Operator update", "Demo request received"
        intro = "A visitor asked for a demo from the Teams page. Follow up from the work email below."
        details = [("Organization", data["organization"]), ("Work email", data["email"]),
                   ("Audience", data["audience"].capitalize()), ("Team size", data["size_band"])]
        link, action = origin + "/operations", "Open the request queue"
    elif kind == "phone_review":
        subject, tag, title = "Assessment incident needs review", "Evaluator update", "Possible phone detected"
        intro = ("One or more attempts need review. Alerts are grouped in five-minute intervals. Open the scorecards "
                 "and look for the Phone review badge to see the incident and any available camera still.")
        link = origin + "/workspace?view=scorecards&drive=" + quote(data["drive_id"], safe="")
        action = "Review assessment scorecards"
    else:
        raise ValueError("Unknown email template.")
    return subject, tag, title, intro, details, link, action, attachment


EMAIL_VISUALS = {
    "welcome": ("workbench", "#ede8ff"),
    "admin_invite": ("workbench", "#ede8ff"),
    "team_invite": ("workbench", "#ede8ff"),
    "password_reset": ("security", "#f0ecfa"),
    "verify_email": ("security", "#f0ecfa"),
    "assessment_invite": ("notebook", "#f0ecfa"),
    "training_reminder": ("notebook", "#f4edd9"),
    "training_scheduled": ("notebook", "#f0ecfa"),
    "candidate_complete": ("finish", "#eef3df"),
    "evaluator_summary": ("checklist", "#eef3df"),
    "phone_review": ("security", "#f0ecfa"),
    "pilot_request": ("checklist", "#eef3df"),
}


def render(kind, data, inline_qr=True):
    subject, tag, title, intro, details, link, action, attachment = message(kind, data)
    escape = html.escape
    subject = " ".join(subject.split())
    art, tint = EMAIL_VISUALS[kind]
    origin = escape(app_origin(), quote=True)
    rows = "".join(
        f'<tr><td style="padding:11px 16px;border-bottom:1px solid #ece8f3;color:#575366">{escape(label)}</td>'
        f'<td align="right" style="padding:11px 16px;border-bottom:1px solid #ece8f3;font-weight:700">{escape(value)}</td></tr>'
        for label, value in details
    )
    facts = (f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
             f'style="margin:22px 0;background:#f8f6fb;border-radius:12px">{rows}</table>') if rows else ""
    button = (f'<a href="{escape(link, quote=True)}" style="display:inline-block;background:#4033b8;color:#ffffff;'
              f'text-decoration:none;font-weight:700;padding:14px 23px;border-radius:9px">{escape(action)}</a>') if link else ""
    qr = ""
    if attachment:
        qr = ('<p style="margin:24px 0 0"><img src="cid:proofloop-check-in" width="156" height="156" '
              'alt="Check-in QR code"></p>') if inline_qr else (
              '<p style="margin:18px 0 0;color:#575366;font-size:14px">The check-in QR code is attached.</p>')
    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
@media screen and (max-width: 520px) {{
  .pl-outer {{ padding: 12px 8px !important; }}
  .pl-copy {{ padding: 22px 18px 12px !important; }}
  .pl-art {{ padding: 5px 18px 16px 0 !important; }}
  .pl-art img {{ width: 126px !important; }}
  .pl-main {{ padding: 24px 18px 28px !important; }}
  .pl-title {{ font-size: 29px !important; }}
}}
</style>
</head>
<body style="margin:0;background:#f6f3ee;color:#211c30;font-family:Arial,Helvetica,sans-serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f6f3ee">
<tr><td align="center" class="pl-outer" style="padding:32px 14px">
<!--[if mso]><table role="presentation" width="680" align="center"><tr><td><![endif]-->
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:680px;background:#ffffff;border:1px solid #e4dfee;border-radius:18px;overflow:hidden">
<tr><td style="padding:20px 28px;background:#241c38;font-size:23px;line-height:1">
<a href="{origin}" style="font-weight:800;color:#ffffff;text-decoration:none">ProofLoop<span style="color:#dffa9e">.</span></a>
</td></tr>
<tr><td style="background:{tint}">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0">
<tr>
<td class="pl-copy" valign="middle" style="padding:33px 12px 33px 36px">
<p style="margin:0 0 10px;color:#48358f;font-size:12px;letter-spacing:.07em;font-weight:700;text-transform:uppercase">{escape(tag)}</p>
<h1 class="pl-title" style="margin:0;color:#211c30;font-size:36px;letter-spacing:-.04em;line-height:1.10;overflow-wrap:anywhere">{escape(title)}</h1>
</td>
<td class="pl-art" width="32%" align="center" valign="middle" style="padding:16px 22px 16px 0">
<img src="{origin}/mail/{art}.png" width="190" alt="" style="display:block;width:100%;max-width:190px;height:auto;border:0">
</td>
</tr>
</table>
</td></tr>
<tr><td class="pl-main" style="padding:32px 36px 36px;font-size:16px;line-height:1.6">
<p style="margin:0 0 22px;color:#575366">{escape(intro)}</p>{facts}{button}{qr}
</td></tr>
<tr><td style="padding:18px 28px;border-top:1px solid #eae5f0;background:#faf8fc;color:#615971;font-size:13px;line-height:1.45">
ProofLoop · AI-assisted coding assessments
</td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr>
</table>
</body></html>"""
    text = "\n".join([title, "", intro, "", *(f"{label}: {value}" for label, value in details),
                      *((action + ": " + link,) if link else ())])
    return {"subject": subject, "html": body, "text": text, **({"attachments": [attachment]} if attachment else {})}


def can_review(connection, workspace_id, email):
    return connection.execute(store.sql("""
        SELECT 1 FROM users u JOIN staff_grants g ON g.user_id = u.id AND g.workspace_id = u.workspace_id
        WHERE u.workspace_id = ? AND u.email = ? AND g.role IN ('admin', 'evaluator')
    """), (workspace_id, email)).fetchone() is not None


def summary_payload(job, data):
    with store.db() as connection:
        if not can_review(connection, data["workspace_id"], job["recipient"]):
            return None
        rows = connection.execute(store.sql("""
            SELECT s.data FROM drive_invites i LEFT JOIN sessions s ON i.session_id = s.id
            WHERE i.drive_id = ?
        """), (data["drive_id"],)).fetchall()
    counts = Counter(invited=len(rows))
    for (encoded,) in rows:
        if not encoded:
            counts["absent"] += 1
            continue
        record = json.loads(encoded)
        if record["stage"] in ("build", "debug") or ((record.get("operation") or {}).get("kind") == "submit"):
            return False
        if record["stage"] == "setup" or record.get("completion_reason") == "not_started":
            counts["absent"] += 1
        else:
            counts[record["stage"]] += 1
    return {**data, "counts": counts}


def claim(now):
    lease = secrets.token_hex(16)
    with store.db() as connection:
        row = connection.execute(store.sql("""
            UPDATE email_outbox SET claim_id = ?, claim_until = ?, attempts = attempts + 1
            WHERE id = (SELECT id FROM email_outbox WHERE status = 'pending'
                        AND available_at <= ? AND claim_until <= ? ORDER BY
                        CASE WHEN kind IN ('assessment_invite','training_scheduled','password_reset','verify_email','team_invite','admin_invite') THEN 0
                             WHEN kind = 'phone_review' THEN 1 ELSE 2 END, available_at, id LIMIT 1)
              AND status = 'pending' AND claim_until <= ?
            RETURNING id, kind, recipient, data, expires, attempts
        """), (lease, now + 120, now, now, now)).fetchone()
    if not row:
        return None
    return dict(zip(("id", "kind", "recipient", "data", "expires", "attempts"), row), lease=lease)


def settle(job, status, event=None, retry=0):
    with store.db() as connection:
        connection.execute(store.sql("""
            UPDATE email_outbox SET status = ?, available_at = ?, claim_until = 0,
                provider_id = ?, data = CASE WHEN ? = 'pending' THEN data ELSE '{}' END
            WHERE id = ? AND claim_id = ?
        """), (status, int(time.time()) + retry, event, status, job["id"], job["lease"]))


def send(client, provider, job, data):
    if provider == "brevo":
        name, email = parseaddr(os.environ["BREVO_FROM"])
        message = render(job["kind"], data, inline_qr=False)
        payload = {"sender": {"email": email, "name": name or "ProofLoop"},
                   "to": [{"email": job["recipient"]}], "subject": message["subject"],
                   "htmlContent": message["html"], "textContent": message["text"],
                   "headers": {"IdempotencyKey": job["id"]}}
        if message.get("attachments"):
            payload["attachment"] = [{"name": item["filename"], "content": item["content"]}
                                     for item in message["attachments"]]
        return client.post(BREVO_URL, headers={"api-key": os.environ["BREVO_API_KEY"]}, json=payload)
    return client.post(RESEND_URL, headers={
        "Authorization": "Bearer " + os.environ["RESEND_API_KEY"],
        "Idempotency-Key": "proofloop/" + job["id"],
    }, json={"from": os.environ["RESEND_FROM"], "to": [job["recipient"]], **render(job["kind"], data)})


def training_reminder_due(code):
    with store.db() as connection:
        row = connection.execute(store.sql("""
            SELECT s.data FROM training_invites f JOIN drive_invites i ON i.code = f.code
            LEFT JOIN sessions s ON s.id = i.session_id WHERE f.code = ?
        """), (code,)).fetchone()
    if not row:
        return False
    if not row[0]:
        return True
    record = json.loads(row[0])
    return record["stage"] in ("setup", "build", "debug") and record["deadline"] > time.time()


def drain(limit=24):
    mode = mail_mode()
    if mode == "disabled":
        return 0
    provider = mail_provider()
    handled = 0
    with httpx.Client(timeout=7) as client:
        for _ in range(limit):
            job = claim(int(time.time()))
            if not job:
                break
            handled += 1
            if ((job["expires"] is not None and job["expires"] <= time.time())
                    or mode == "test" and job["recipient"].casefold() != os.environ["RESEND_TEST_RECIPIENT"].casefold()):
                settle(job, "skipped")
                continue
            try:
                data = json.loads(job["data"])
                if job["kind"] == "evaluator_summary":
                    data = summary_payload(job, data)
                    if data is None:
                        settle(job, "skipped")
                        continue
                    if data is False:
                        settle(job, "pending", retry=60)
                        continue
                elif job["kind"] == "phone_review":
                    with store.db() as connection:
                        allowed = can_review(connection, data["workspace_id"], job["recipient"])
                    if not allowed:
                        settle(job, "skipped")
                        continue
                elif job["kind"] == "training_reminder" and not training_reminder_due(data["code"]):
                    settle(job, "skipped")
                    continue
                elif job["kind"] in ("team_invite", "admin_invite", "password_reset", "verify_email"):
                    token_hash = hashlib.sha256(data["token"].encode()).hexdigest()
                    now = int(time.time())
                    with store.db() as connection:
                        if job["kind"] in ("team_invite", "admin_invite"):
                            available = staff.pending(connection, token_hash, job["recipient"], now)
                        else:
                            table = "password_resets" if job["kind"] == "password_reset" else "email_verifications"
                            available = connection.execute(store.sql(
                                f"SELECT 1 FROM {table} WHERE token = ? AND expires > ?"
                            ), (token_hash, now)).fetchone()
                    if not available:
                        settle(job, "skipped")
                        continue
                result = send(client, provider, job, data)
                if result.is_success:
                    settle(job, "sent", result.json().get("messageId" if provider == "brevo" else "id"))
                elif provider == "brevo" and result.status_code == 400 and result.json().get("code") == "duplicate_parameter":
                    settle(job, "sent")
                elif result.status_code in (408, 409, 429) or result.status_code >= 500:
                    backoff = min(3600, 30 * 2 ** min(job["attempts"], 7))
                    settle(job, "pending", f"http-{result.status_code}", backoff)
                    if result.status_code == 429:
                        break
                else:
                    settle(job, "failed", f"http-{result.status_code}")
                time.sleep(0.45)
            except (httpx.HTTPError, ValueError):
                settle(job, "pending", "delivery-error", min(3600, 30 * 2 ** min(job["attempts"], 7)))
    return handled


async def worker():
    while True:
        try:
            await asyncio.to_thread(drain)
        except Exception as error:
            logger.warning("Notification worker encountered %s", type(error).__name__)
        await asyncio.sleep(15)
