import io
import re
from datetime import datetime, timezone

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import rubric as rules
from .intelligence import laya_scores, turn_stage

def fraction(results):
    total = sum(case["weight"] for case in results)
    passed = sum(case["weight"] for case in results if case["passed"])
    return passed / total if total else 0

def followup_levels(turn):
    prompt = turn["prompt"]
    evidence = (turn.get("evidence") or [{}])[0]
    references_case = bool(evidence and evidence["name"].casefold() in prompt.casefold())
    describes_failure = bool(re.search(r"\b(fail(?:ed|ing|ure)?|actual|instead|mismatch|unexpected|regression)\b", prompt, re.I))
    proposes_change = bool(re.search(r"\b(fix|change|replace|return|handle|modify|update|investigate|adjust)\b", prompt, re.I))
    checks_behavior = bool(re.search(r"\b(keep|preserve|only|unchanged|still|verify|assert|re-?run)\b", prompt, re.I))
    grounds_result = (references_case and (describes_failure or proposes_change)) or (describes_failure and bool(
        re.search(r"\b(expected|return|returns|got|input|observed)\b", prompt, re.I)))
    return {"evidence": 2 if evidence and grounds_result else int(grounds_result or describes_failure),
            "focus": int(proposes_change) + int(proposes_change and checks_behavior)}


def rubric_turns(turns):
    initial = next((turn for turn in turns if turn_stage(turn) == "build"), {})
    seen = set()
    candidates = []
    for turn in turns:
        normalized = " ".join(re.findall(r"\w+", turn["prompt"].casefold()))
        key = turn_stage(turn), normalized
        if not normalized or key in seen:
            continue
        seen.add(key)
        if turn is not initial:
            candidates.append(turn)
    def evidence_strength(turn):
        levels = followup_levels(turn)
        return sum(levels.values()), bool(turn.get("evidence")), turn_stage(turn) == "debug"
    followup = max(candidates, key=evidence_strength, default={})
    return initial, followup


def rule_levels(initial, followup):
    prompt = initial.get("prompt", "")
    match = lambda pattern: bool(re.search(pattern, prompt, re.I))
    interface = match(r"\b(solve|function|inputs?|arguments?|parameters?)\b|\bsolve\(")
    output = match(r"\b(returns?|outputs?|produce|yield)\b")
    constraint = match(r"\b(must|only|use|avoid|without|preserve|keep|never)\b")
    specific = match(r"\b(python|javascript|library|libraries|complexity|integers?|linear|constant|in.place)\b|\bO\(")
    edge = match(r"\b(examples?|edge|zero|empty|boundary|negative|exhausted|overdue|duplicates?)\b|=>|->")
    expectation = match(r"\b(expected|returns?|none|null|undefined)\b|=>|->")
    verify = match(r"\b(tests?|verify|assert|validate|check)\b")
    concrete = match(r"\b(tests?|verify|assert|validate|check)\b.{0,100}(\d|\b(empty|overdue|boundary|exhausted|zero|negative|duplicates?|none|null)\b|==)")
    return dict(contract=int(interface) + int(output),
                constraints=int(constraint) + int(specific),
                examples=int(edge) + int(edge and expectation),
                verification=int(verify) + int(concrete),
                **(followup_levels(followup) if followup else {"evidence": 0, "focus": 0}))


def rubric_score(record, use_laya=True):
    reasons = {}
    if record.get("scoring_version", 1) == rules.VERSION:
        from . import grounding
        challenge = record["challenge"]
        def evaluate(turn):
            return grounding.followup(challenge, turn)
        initial, followup = rules.select(record["turns"], evaluate)
        levels, reasons = grounding.quality(challenge, initial.get("prompt", ""))
        levels.update(evaluate(followup or {"prompt": ""}))
    elif record.get("scoring_version") == 2:
        initial, followup = rules.select(record["turns"])
        levels = {**rules.build_levels(initial.get("prompt", "")),
                  **rules.improvement_levels(followup or {"prompt": ""})}
    else:
        initial, followup = rubric_turns(record["turns"])
        levels = rule_levels(initial, followup)
    # Only ambiguous (partial credit) anchors need independent corroboration.
    partial = [row for row in record["challenge"]["rubric"] if levels[row["id"]] == 1]
    model, status = {}, "automatic" if use_laya else "synthetic-reference"
    if use_laya and partial:
        model, status = laya_scores(
            {"rubric": partial}, initial, followup, scope=record.get("ai_workspace") or record.get("id")
        )
    rows = []
    for row in record["challenge"]["rubric"]:
        key = row["id"]
        decision = model.get(key)
        improvement = key in ("evidence", "focus")
        turn = followup if improvement else initial
        corroborated = bool(decision and decision.get("signal") == "present")
        usable = bool(turn and corroborated and not decision["review"])
        level = levels[key]
        maximum = 5 if improvement else 10
        case = next(iter(turn.get("evidence", [])), {})
        rows.append({"id": key, "label": row["label"], "points": level * maximum / 2, "maximum": maximum,
                     "reason": reasons.get(key, row["anchors"][level]), "evidence": (turn.get("prompt") or "")[:500],
                     "turn_id": turn.get("id"), "stage": turn_stage(turn) if turn else None,
                     "case_name": case.get("name"), "run_id": case.get("run_id"), "revision_id": case.get("revision_id"),
                     "source": "Rule-based" if turn else "No evidence",
                     "calibration": decision.get("profile") if decision else None,
                     "model_check": ("supported" if usable else "abstained" if decision["review"] else "disagreed") if decision else None,
                     "review": bool(decision and not usable), "confidence": decision["confidence"] if decision else None,
                     "laya_suggested_points": None,
                     "review_reason": ("No reliable signal from Laya." if decision["review"]
                                       else "Laya did not identify this evidence.") if decision and not usable else None})
    if status == "laya" and any(row["review"] for row in rows):
        status = "inconclusive"
    return rows, "inconclusive" if status == "review-required" else status

def score(record):
    rubric = record.get("graded_rubric") or []
    quality = sum(row["points"] for row in rubric if row["id"] not in ("evidence", "focus"))
    improvement = sum(row["points"] for row in rubric if row["id"] in ("evidence", "focus"))
    build = round(30 * fraction(record.get("build_results") or []), 2)
    debug = round(20 * fraction(record.get("debug_results") or []), 2)
    return {"version": record.get("scoring_version", 1), "quality": quality, "improvement": improvement, "build": build, "debug": debug,
            "total": round(quality + improvement + build + debug, 2), "rubric": rubric,
            "laya": "inconclusive" if record.get("laya_status") == "review-required" else record.get("laya_status", "pending")}

def tokens(record):
    return sum(turn["usage"]["input"] + turn["usage"]["output"] for turn in record["turns"])

def token_metrics(record):
    turns = record["turns"]
    input_tokens = sum(turn["usage"]["input"] for turn in turns)
    output_tokens = sum(turn["usage"]["output"] for turn in turns)
    saved = sum(turn["context"]["saved"] for turn in turns)
    total = input_tokens + output_tokens
    return {"input": input_tokens, "output": output_tokens, "total": total,
            "cache_hits": sum(turn["usage"].get("cached", 0) for turn in turns),
            "estimated_saved": saved, "estimated_full_history_total": total + saved,
            "debug_prompts": sum(turn_stage(turn) == "debug" for turn in turns)}

def review_counts(record):
    if record.get("decision"):
        return dict(pending_reviews=0, escalations=0, phone_review=False)
    incidents = [e for e in record["events"] if e.get("incident_kind")]
    pending = [e for e in incidents if not e.get("reviews") and
               (e.get("counted") or e["incident_kind"] in {"clipboard", "phone_visible", "multiple_faces", "material_visible"})]
    return dict(pending_reviews=len(pending),
                escalations=sum(bool(e.get("reviews")) and e["reviews"][-1]["decision"] == "escalated" for e in incidents),
                phone_review=any(e["incident_kind"] == "phone_visible" for e in pending))


def review_required(record):
    reviews = review_counts(record)
    return not record.get("decision") and bool(reviews["pending_reviews"] or reviews["escalations"] or record.get("regression_review"))


def excluded(record):
    return record.get("decision", {}).get("action") in ("reject", "retest")


def export(records):
    workbook = Workbook()
    scores = workbook.active
    scores.title = "Scorecards"
    scores.append(["Candidate", "Challenge", "Stage", "Prompt quality /40", "Improvement /10", "Build /30", "Debug /20", "Total /100", "Tokens used", "Budget", "Synthetic", "Laya",
                   "Full-history total (est.)", "Input avoided (est.)", "Cached input (included)", "Debug prompts",
                   "Grading status", "Completion reason", "Ended (UTC)", "Build revision", "Debug revision",
                   "Integrity flags", "Window exits", "Disqualification reason",
                   "Assessment type", "Group", "Round", "Attempt ID", "Pending reviews", "Escalations", "Pending phone review", "Uncertain model checks", "Review status", "Confirmed score /100", "Decision", "Staff reason", "Replacement invitation", "Original attempt", "Rubric version"])
    usage = workbook.create_sheet("Token analytics")
    usage.append(["Candidate", "Request", "Model", "Input", "Output", "Cached input", "Full history estimate", "Compact estimate", "Estimated saved", "Source",
                  "Phase", "Estimator", "Reasoning (included in output)", "Attempt ID"])
    evidence = workbook.create_sheet("Rubric evidence")
    evidence.append(["Candidate", "Criterion", "Points", "Maximum", "Reason", "Prompt excerpt", "Source", "Uncertain model check", "Confidence", "Original points", "Original evaluator",
                     "Phase", "Prompt ID", "Public case", "Run ID", "Revision ID", "Laya suggestion", "Review reason", "Attempt ID", "Evidence check", "Calibration profile"])
    reporting_label = {"individual": "Individual assessment", "cohort": "Training cohort",
                       "placement": "Placement drive", "practice": "Practice", "synthetic": "Synthetic"}
    for record in records:
        result = score(record)
        metrics = token_metrics(record)
        report = record.get("report", {})
        operation = record.get("operation") or {}
        ended = record.get("ended_at")
        last = record.get("last_submission") or {}
        status = ("Disqualified" if record["stage"] == "disqualified" else
                  "Grading" if operation.get("kind") == "submit" else
                  "Needs review" if record["stage"] in ("complete", "expired") and last.get("state") == "failed" else
                  "Graded" if record["stage"] == "complete" or record.get("completion_reason") == "time_limit" else
                  "Provisional")
        points = ([None] * 5 if status == "Disqualified" else [result[k] for k in ("quality", "improvement", "build", "debug", "total")])
        proctor = record.get("proctor") or {}
        reviews = review_counts(record)
        confirmed = not record.get("practice") and status == "Graded" and not review_required(record) and not excluded(record)
        decision = record.get("decision", {})
        scores.append([record["candidate"], record["challenge"]["title"], record["stage"], *points,
                       metrics["total"], record["challenge"]["budget"], record["synthetic"], result["laya"],
                       metrics["estimated_full_history_total"], metrics["estimated_saved"], metrics["cache_hits"], metrics["debug_prompts"],
                       status, record.get("completion_reason"), datetime.fromtimestamp(ended, timezone.utc).isoformat() if ended else None,
                       record.get("build_revision"), record.get("debug_revision"),
                       proctor.get("flags"), proctor.get("exits"), proctor.get("reason") if status == "Disqualified" else None,
                       reporting_label.get(report.get("source")), report.get("group_name"), report.get("round_name"),
                       record["id"], reviews["pending_reviews"], reviews["escalations"], reviews["phone_review"],
                       sum(row["review"] for row in result["rubric"]),
                       "Unverified practice" if record.get("practice") else decision["action"].title() if excluded(record) else "Confirmed" if confirmed else "Review pending" if status == "Graded" else status,
                       result["total"] if confirmed else None, decision.get("action"), decision.get("reason"),
                       decision.get("replacement"), record.get("retest_of"), result["version"]])
        for turn in record["turns"]:
            totals, context = turn["usage"], turn["context"]
            usage.append([record["candidate"], turn["id"], turn["model"], totals["input"], totals["output"], totals["cached"],
                          context["full"], context["compact"], context["saved"], "Synthetic" if record["synthetic"] else "Provider",
                          turn_stage(turn), context.get("estimator", "Legacy estimate"), totals.get("reasoning"), record["id"]])
        for row in result["rubric"]:
            evidence.append([record["candidate"], row["label"], row["points"], row["maximum"], row["reason"], row["evidence"],
                             row["source"], row["review"], row["confidence"], (row.get("original") or {}).get("points"), (row.get("original") or {}).get("source"),
                             row.get("stage"), row.get("turn_id"), row.get("case_name"), row.get("run_id"), row.get("revision_id"),
                             row.get("laya_suggested_points"), row.get("review_reason"), record["id"], row.get("model_check"), row.get("calibration")])
    for sheet in workbook:
        sheet.freeze_panes = "C2"
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            width = max(len(str(cell.value or "")) for cell in column)
            sheet.column_dimensions[get_column_letter(column[0].column)].width = min(max(width + 3, 14), 65)
            for cell in column:
                if cell.row == 1:
                    cell.fill = PatternFill("solid", fgColor="183830")
                    cell.font = Font(bold=True, color="FFFFFF")
                elif isinstance(cell.value, str):
                    cell.data_type = "s"
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
