"use client";

import { useEffect, useState } from "react";
import {
  Download,
  FlaskConical,
  GitBranch,
  KeyRound,
  LockKeyhole,
} from "lucide-react";
import {
  type Evidence,
  type ReportSource,
  type ReviewedSession,
  type Summary,
  format,
  json,
  languageName,
  request,
  requestWhenReady,
  stageName,
  time,
} from "./types";
import { ErrorBox, Modal, Pill, ScoreTiles } from "./ui";
import "./assessment-proctor.css";

export function RoleGate({
  role,
  login,
}: {
  role: string;
  login: (key: string) => Promise<void>;
}) {
  const [key, setKey] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="gate">
      <span className="soft-icon">
        <LockKeyhole size={22} />
      </span>
      <h1>{role} access</h1>
      <p>Enter the workspace access key to continue.</p>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await login(key);
          } catch (failure) {
            setError((failure as Error).message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          Access key
          <input
            type="password"
            autoComplete="current-password"
            required
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
        <ErrorBox error={error} />
        <button className="btn primary" disabled={busy}>
          <KeyRound size={16} />
          {busy ? "Checking…" : "Unlock workspace"}
        </button>
      </form>
    </div>
  );
}

export { Admin } from "./challenge-authoring";

const reportSources: Record<ReportSource, string> = {
  individual: "Individual assessments",
  cohort: "Training cohorts",
  placement: "Placement drives",
  practice: "Practice",
  synthetic: "Synthetic samples",
};

function reportSource(record: Summary): ReportSource {
  return record.report?.source ?? (record.synthetic ? "synthetic" : "practice");
}

function exclusion(r: Summary) {
  return r.decision?.action === "reject" ? "Rejected" : r.decision?.action === "retest" ? "Retest issued" : "";
}

function hasFinalScore(record: Summary) {
  return !record.practice && !exclusion(record) && !record.review_required && !record.finalizing && !record.evaluation_error &&
    (record.stage === "complete" || record.completion_reason === "time_limit");
}

function IncidentPhoto({ sessionId, incidentId, workspace, clip = false }: { clip?: boolean; sessionId: string; incidentId: string; workspace: string }) {
  const [image, setImage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => () => { if (image) URL.revokeObjectURL(image); }, [image]);

  async function load() {
    setError("");
    try {
      const response = await fetch("/api/v1/evaluation/" + sessionId + "/incidents/" + incidentId + (clip ? "/clip" : "/image"), {
        headers: workspace ? { "X-Workspace-Key": workspace } : {},
        cache: "no-store",
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) throw new Error("This evidence is unavailable or has expired.");
      setImage(URL.createObjectURL(await response.blob()));
    } catch (failure) {
      setError((failure as Error).message);
    }
  }

  return (
    <div className="event-body integrity-photo">
      {image
        ? <img src={image} alt={clip ? "Silent incident replay" : "Assessment camera photo"} width={360} />
        : <button className="btn secondary small" type="button" onClick={load}>{clip ? "Play silent recording" : "View photo"}</button>}
      {image && <button type="button" className="btn secondary small" onClick={() => setImage("")}>Close {clip ? "replay" : "photo"}</button>}
      <ErrorBox error={error} />
    </div>
  );
}

export function Evaluate({
  workspace,
  initial,
  driveId,
}: {
  workspace: string;
  initial: Summary[];
  driveId?: string;
}) {
  const query = driveId ? "?drive_id=" + encodeURIComponent(driveId) : "";
  const [records, setRecords] = useState(initial);
  const [detail, setDetail] = useState<ReviewedSession>();
  const [note, setNote] = useState("");
  const [editSaved, setEditSaved] = useState(false);
  const [error, setError] = useState("");
  const [source, setSource] = useState<ReportSource>(
    () => initial.some((row) => reportSource(row) === "individual")
      ? "individual"
      : initial[0] ? reportSource(initial[0]) : "individual",
  );
  const [groupId, setGroupId] = useState("");
  const [adjustment, setAdjustment] = useState<Evidence>();
  const [level, setLevel] = useState(0);
  const [reason, setReason] = useState("");
  const sourceRows = driveId ? records : records.filter((row) => reportSource(row) === source);
  const scopedGroups = !driveId && (source === "cohort" || source === "placement");
  const groups = new Map<string, string>();
  if (scopedGroups) {
    for (const { report } of sourceRows) {
      if (report?.group_id && report.group_name)
        groups.set(report.group_id, report.group_name);
    }
  }
  const group = groups.has(groupId) ? groupId : groups.keys().next().value;
  const selected = group
    ? sourceRows.filter((row) => row.report?.group_id === group)
    : sourceRows;
  const [reviewFilter, setReviewFilter] = useState("");
  const [search, setSearch] = useState("");
  const [accepting, setAccepting] = useState(false);
  const visible = selected.filter(r =>
    [r.candidate, r.id, r.challenge.title].some(v => v.toLowerCase().includes(search.trim().toLowerCase())) &&
    (!reviewFilter || (reviewFilter === "pending" ? r.pending_reviews :
      reviewFilter === "phone" ? r.phone_review : reviewFilter === "failed" ? r.evaluation_error :
      reviewFilter === "grading" ? r.finalizing :
      reviewFilter === "reject" || reviewFilter === "retest" ? r.decision?.action === reviewFilter :
      reviewFilter === "confirmed" ? hasFinalScore(r) : r.escalations)));
  const complete = selected.filter(hasFinalScore);
  const average = complete.length
    ? complete.reduce((sum, r) => sum + r.score.total, 0) / complete.length
    : 0;
  const usage = selected.length
    ? selected.reduce((sum, r) => sum + r.used, 0) / selected.length
    : 0;

  useEffect(() => {
    const timer = window.setInterval(
      () =>
        request<Summary[]>("/evaluation" + query, { workspace })
          .then(setRecords)
          .catch(() => {}),
      12000,
    );
    return () => window.clearInterval(timer);
  }, [workspace, query]);

  const openId = detail?.id;
  const watchReview = detail && (detail.busy || detail.score.laya === "queued" || ["setup", "build", "debug"].includes(detail.stage));
  useEffect(() => {
    if (!openId || !watchReview) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      request<ReviewedSession>("/evaluation/" + openId, {
        workspace, signal: controller.signal,
      }).then((next) => setDetail((current) =>
        current?.id === next.id && (next.session_revision ?? 0) >= (current.session_revision ?? 0)
          ? next : current,
      )).catch(() => {});
    }, 4500);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [openId, watchReview, workspace]);

  async function retryEvaluation() {
    if (!detail || detail.busy) return;
    setError("");
    try {
      const next = await request<ReviewedSession>("/evaluation/" + detail.id + "/retry", { method: "POST", workspace });
      setDetail((current) => current?.id === next.id ? next : current);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }

  async function load(id: string) {
    setError("");
    try {
      const data = await request<ReviewedSession>("/evaluation/" + id, {
        workspace,
      });
      setDetail(data);
      setNote(data.note || "");
      setEditSaved(false);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  async function download() {
    setError("");
    try {
      const params = new URLSearchParams(query);
      if (!driveId) {
        params.set("source", source);
        if (group) params.set("group_id", group);
      }
      const response = await fetch("/api/v1/evaluation/export.xlsx?" + params, {
        headers: workspace ? { "X-Workspace-Key": workspace } : undefined,
      });
      if (!response.ok) throw new Error("Excel export failed.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "proofloop-scorecards.xlsx";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  async function reviewIncident(id: string, version: number, decision: string, reason: string) {
    if (!detail) return;
    setError("");
    try {
      const updated = await request<ReviewedSession>("/evaluation/" + detail.id + "/incidents/" + id + "/review", {
        method: "PUT", data: { decision, reason, version },
      });
      setDetail(current => current?.id === updated.id ? updated : current);
      setRecords(rows => rows.map(row => row.id === updated.id ? { ...row, review_required: updated.review_required, phone_review: updated.phone_review, pending_reviews: updated.pending_reviews, escalations: updated.escalations } : row));
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  async function decide(action: string, reason: string) {
    if (!detail || accepting) return;
    if (!window.confirm(action === "retest" ? "Close this attempt and issue a new seven-day invitation? This decision is final." :
      action === "reject" ? "Reject this attempt and exclude its score? This decision is final." : "Clear all concerns and release this score? This decision is final.")) return;
    setAccepting(true);
    setError("");
    try {
      const updated = await request<ReviewedSession>("/evaluation/" + detail.id + "/decision", {
        method: "PUT", data: { action, reason, version: detail.session_revision },
      });
      setDetail(current => current?.id === updated.id ? updated : current);
      setRecords(rows => rows.map(r => r.id === updated.id ?
        { ...r, decision: updated.decision, score: updated.score, pending_reviews: 0, phone_review: false, escalations: 0, review_required: updated.review_required } : r));
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setAccepting(false);
    }
  }
  async function saveNote() {
    if (!detail) return;
    try {
      await request("/evaluation/" + detail.id + "/note", {
        method: "PUT",
        workspace,
        data: { note },
      });
      setEditSaved(true);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  async function adjust() {
    if (!detail || !adjustment) return;
    setError("");
    try {
      const updated = await request<ReviewedSession>(
        "/evaluation/" + detail.id + "/rubric/" + adjustment.id,
        { workspace, method: "PUT", data: { level, reason } },
      );
      setDetail(updated);
      setRecords((previous) =>
        previous.map((row) =>
          row.id === updated.id ? { ...row, score: updated.score, review_required: updated.review_required } : row,
        ),
      );
      setAdjustment(undefined);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  return (
    <>
      <div className="page-heading headings-row">
        <div>
          <h1>{detail ? detail.candidate : "Assessment reviews"}</h1>
          <p>
            {detail
              ? detail.challenge.title + " / " + stageName(detail.stage)
              : "Compare outcomes, token usage, and the evidence behind each score."}
          </p>
        </div>
        <div className="actions">
          {detail && (
            <button
              className="btn secondary"
              onClick={() => setDetail(undefined)}
            >
              Back to scorecards
            </button>
          )}
          <button className="btn primary" onClick={download} disabled={!selected.length}>
            <Download size={16} /> Export Excel
          </button>
        </div>
      </div>
      <ErrorBox error={error} />
      {detail ? (
        <>
          {detail.proctor && (
            <section className="integrity-report">
              <h2>{detail.stage === "disqualified" ? "Assessment disqualified" : "Assessment integrity"}</h2>
              {detail.proctor.reason && <p>{detail.proctor.reason}</p>}
              <p>{detail.proctor.exits} exits (tab switches or window exits) · {detail.proctor.flags}/{detail.proctor.flag_limit} counted flags</p>
              <p>{detail.pending_reviews ?? 0} awaiting review · {detail.escalations ?? 0} escalated</p>
              {detail.phone_review && <p><Pill tone="amber">Phone review</Pill> A camera check reported a possible phone.</p>}
              <p>{detail.events.filter(e => e.incident_id && !e.setup_photo && !e.counted).length} review signals · {detail.events.filter(e => e.has_clip).length} silent recordings · {detail.events.filter(e => e.setup_photo).length} setup photos</p>
              <p>Check the evidence in the timeline before deciding. Browser detections can be wrong. Media expires {detail.proctor.retention_days} days after capture.</p>
            </section>
          )}
          {detail.retest_of && <p>Retest of attempt <code>{detail.retest_of}</code></p>}
          {detail.decision ? <section className="integrity-report" role="status">
            <h2>{detail.practice ? "Unverified practice" : exclusion(detail) || "Concerns cleared"}</h2>
            <p>{detail.decision.name} · {detail.decision.at && time(detail.decision.at)}</p>
            <p>{detail.decision.reason}</p>
            {detail.decision.replacement && <p>New invitation created for seven days. Check delivery or share the new code from the invitation roster.</p>}
          </section> : !workspace && !detail.finalizing && !detail.evaluation_error &&
            ["complete","expired","disqualified"].includes(detail.stage) &&
            (detail.stage === "disqualified" || detail.events.some(e => e.incident_id && !e.setup_photo)) &&
            <section className="integrity-report">
              <h2>Resolve this attempt</h2>
              <p>A flag alone does not establish misconduct. Retesting and rejection exclude this score from confirmed results. The original record stays available.</p>
              <form className="signal-review" key={detail.id} onSubmit={e => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                void decide(String(data.get("action")), String(data.get("reason")));
              }}>
                <label>Outcome<select name="action" required defaultValue="">
                  <option value="" disabled>Choose an outcome</option>
                  {detail.stage !== "disqualified" && <option value="clear">Clear concerns and release score</option>}
                  <option value="retest">Issue retest · 7 days</option>
                  <option value="reject">Reject this attempt</option>
                </select></label>
                <label>Reason for staff records<textarea required name="reason" minLength={5} maxLength={500} /></label>
                <button disabled={accepting} className="btn secondary small">Confirm outcome</button>
              </form>
            </section>}
          {detail.finalizing ? (
            <p className="phase-banner" role="status">Evaluating the saved revision. The scorecard will update when grading finishes.</p>
          ) : detail.evaluation_error ? (
            <div className="phase-banner" role="status">
              <div><strong>Grading needs review</strong><span>{detail.evaluation_error}</span></div>
              <button className="btn secondary small" onClick={retryEvaluation}>Retry grading</button>
            </div>
          ) : detail.completion_reason === "time_limit" ? (
            <p className="phase-banner">Automatically submitted at the time limit{detail.ended_at ? " · " + time(detail.ended_at) : ""}.</p>
          ) : null}
          <div className="review-score">
            <div>
              <span>{exclusion(detail) || (detail.stage === "disqualified" ? "Disqualified" : hasFinalScore(detail) ? "Final score" : "Provisional score")}</span>
              <strong>
                {detail.stage === "disqualified" ? "—" : <>{format(detail.score.total)} <small>/ 100</small></>}
              </strong>
            </div>
            <div>
              <span>AI tokens used</span>
              <strong>{format(detail.used)}</strong>
            </div>
            <div>
              <span>Estimated input saved</span>
              <strong>{format(detail.saved)}</strong>
            </div>
            {detail.token_metrics && (
              <div>
                <span>Debug prompts</span>
                <strong>{format(detail.token_metrics.debug_prompts)}</strong>
              </div>
            )}
            <Pill tone={detail.synthetic || detail.stage === "disqualified" ? "amber" : watchReview ? "green" : ""}>
              {detail.synthetic ? "Synthetic" : detail.busy ? "Grading" : stageName(detail.stage)}
            </Pill>
          </div>
          {detail.stage !== "disqualified" && <ScoreTiles score={detail.score} />}
          <div className="review-grid">
            <section className="panel review-panel">
              <h2>Rubric evidence</h2>
              <p>Automatic rubric v{detail.score.version ?? 1} · {detail.score.laya === "queued" ? "Laya is checking partial credit in the background." :
                detail.score.laya === "unavailable" ? "Laya unavailable. Rubric points stand." :
                detail.score.rubric.filter(row => row.source === "Laya" || row.model_check === "supported").length + " evidence checks supported by Laya. The rubric sets points."}</p>
              {detail.score.rubric.map((row) => (
                <div className="rubric-row" key={row.id}>
                  <div>
                    <strong>{row.label}</strong>
                    <Pill tone={row.review ? "amber" : "green"}>
                      {row.review ? "Rubric used" : row.source}
                    </Pill>
                  </div>
                  <span>
                    {format(row.points)} / {row.maximum} / {row.reason}
                  </span>
                  {row.evidence && <blockquote>{row.evidence}</blockquote>}
                  {row.stage && (
                    <small>
                      {row.stage === "debug" ? "Debug prompt" : "Build prompt"}
                      {row.case_name ? ` · ${row.case_name}` : ""}
                      {row.run_id ? ` · Run ${row.run_id.slice(0, 7)}` : ""}
                    </small>
                  )}
                  {row.model_check && <small>{row.model_check === "supported" ? "Laya also found this evidence." : row.review_reason}</small>}
                  {row.confidence !== null && (
                    <small>
                      {row.calibration ? "Calibrated evidence signal" : "Laya signal confidence"} {Math.round(row.confidence * 100)}%
                    </small>
                  )}
                  {row.review && row.laya_suggested_points != null && (
                    <small>
                      Laya suggested {format(row.laya_suggested_points)} /{" "}
                      {row.maximum}. {row.review_reason}
                    </small>
                  )}
                  {!detail.decision && (detail.stage === "complete" ||
                    detail.stage === "expired") && (
                    <button
                      className="plain-link rubric-adjust"
                      onClick={() => {
                        setLevel(Math.round((row.points / row.maximum) * 2));
                        setReason("");
                        setError("");
                        setAdjustment(row);
                      }}
                    >
                      Adjust rubric
                    </button>
                  )}
                </div>
              ))}
              <label>
                Evaluator notes
                <textarea
                  value={note}
                  onChange={(e) => {
                    setNote(e.target.value);
                    setEditSaved(false);
                  }}
                  maxLength={3000}
                  rows={4}
                />
              </label>
              <button className="btn secondary small" onClick={saveNote}>
                {editSaved ? "Saved" : "Save note"}
              </button>
            </section>
            <section className="panel review-panel">
              <h2>Session timeline</h2>
              {[...detail.events].reverse().map((event, index) => {
                const turn = detail.turns.find((t) => t.id === event.turn_id);
                const run = detail.published_runs.find(
                  (r) => r.id === event.run_id,
                );
                const revision = detail.revisions.find(
                  (r) => r.id === event.revision_id,
                );
                return (
                  <details className="event" key={event.incident_id || event.at + "-" + index}>
                    <summary>
                      <GitBranch size={15} />
                      <strong>{event.type}</strong>
                      <span>{time(event.observed_at ?? event.at)}{event.client_reported ? " · Browser reported" : ""}</span>
                    </summary>
                    {event.incident_id && (
                      <div className="event-body">
                        {event.setup_photo ? "Pre-assessment photo" : event.counted ? "Counted toward the flag limit" : "For evaluator review"}
                        {event.characters && event.milliseconds ? " · " + event.characters + " characters in " + (event.milliseconds / 1000).toFixed(1) + " seconds" : ""}
                      </div>
                    )}
                    {event.incident_id && event.has_clip && (
                      <IncidentPhoto key={detail.id + event.incident_id + "-clip"} clip sessionId={detail.id} incidentId={event.incident_id} workspace={workspace} />
                    )}
                    {event.incident_id && event.has_image && (
                      <IncidentPhoto key={detail.id + event.incident_id} sessionId={detail.id} incidentId={event.incident_id} workspace={workspace} />
                    )}
                    {event.incident_id && !event.setup_photo && !workspace && (
                      <div className="event-body">
                        {event.reviews?.map((review,i) => <p key={i}><strong>{review.name} · {review.decision}</strong> · {time(review.at)}<br />{review.reason}</p>)}
                        {!detail.decision && <form className="signal-review" key={event.reviews?.length ?? 0} onSubmit={e => {
                          e.preventDefault();
                          const form = new FormData(e.currentTarget);
                          void reviewIncident(event.incident_id!, event.reviews?.length ?? 0, String(form.get("decision")), String(form.get("reason")));
                        }}>
                          <label>Review outcome<select name="decision" required defaultValue="">
                            <option value="" disabled>Select outcome</option><option value="cleared">Clear concern</option>
                            <option value="escalated">Escalate for further review</option>
                          </select></label>
                          <label>Evidence and reason<textarea name="reason" minLength={8} maxLength={500} required /></label>
                          <small>Visible to your review team. This leaves the original score and flag count intact.</small>
                          <button type="submit" className="btn secondary small">Record review</button>
                        </form>}
                      </div>
                    )}
                    {revision && (
                      <div className="event-body">
                        <small>
                          Revision {revision.id.slice(0, 8)} / {revision.source}
                        </small>
                        <pre>
                          {revision.code}
                          {revision.adapter ? "\n" + revision.adapter : ""}
                        </pre>
                      </div>
                    )}
                    {turn && (
                      <div className="event-body">
                        <strong>
                          {turn.stage === "debug"
                            ? "Candidate debug prompt"
                            : "Candidate build prompt"}
                        </strong>
                        <p>{turn.prompt}</p>
                        <p>{turn.message}</p>
                        <small>
                          {format(turn.usage.input + turn.usage.output)} tokens
                          / {format(turn.context.saved)} estimated saved
                        </small>
                      </div>
                    )}
                    {run && (
                      <div className="event-body">
                        {run.counts.passed} / {run.counts.total} tests passed
                      </div>
                    )}
                  </details>
                );
              })}
              {(["build_results", "debug_results"] as const).map((key) =>
                detail[key]?.length ? (
                  <details className="event" key={key}>
                    <summary>
                      <FlaskConical size={15} />
                      <strong>
                        {key === "build_results"
                          ? "Build test breakdown"
                          : "Debug test breakdown"}
                      </strong>
                      {detail.checkpoints[key === "build_results" ? "build" : "debug"] && (
                        <span>Revision {detail.checkpoints[key === "build_results" ? "build" : "debug"]?.slice(0, 8)}</span>
                      )}
                    </summary>
                    {detail[key].map((row) => (
                      <div className="event-body" key={row.id}>
                        {row.passed ? "✓" : "×"} {row.name}
                        {row.hidden ? " / hidden" : ""}
                        {!row.passed && (
                          <dl>
                            <dt>Input</dt><dd><code>{json(row.args)}</code></dd>
                            <dt>Expected</dt><dd><code>{json(row.expected)}</code></dd>
                            <dt>{row.error ? "Error" : "Actual"}</dt>
                            <dd><code>{row.error || json(row.actual)}</code></dd>
                          </dl>
                        )}
                      </div>
                    ))}
                  </details>
                ) : null,
              )}
            </section>
          </div>
        </>
      ) : (
        <>
          {!driveId && (
            <div className="score-report-filters">
              <label>
                Assessment type
                <select value={source} onChange={(event) => {
                  setSource(event.target.value as ReportSource);
                  setGroupId("");
                  setError("");
                }}>
                  {Object.entries(reportSources).map(([key, label]) => (
                    <option key={key} value={key}>{label}</option>
                  ))}
                </select>
              </label>
              {scopedGroups && groups.size > 0 && (
                <label>
                  {source === "cohort" ? "Training cohort" : "Placement drive"}
                  <select value={group} onChange={(event) => setGroupId(event.target.value)}>
                    {[...groups].map(([id, name]) => (
                      <option key={id} value={id}>{name}</option>
                    ))}
                  </select>
                </label>
              )}
            </div>
          )}
          <div className="overview-stats">
            <div>
              <div>
                <strong>{selected.length}</strong>
                <small>Candidate sessions</small>
              </div>
            </div>
            <div>
              <div>
                <strong>{complete.length ? format(average) : "—"}</strong>
                <small>Average confirmed score · {complete.length} confirmed</small>
              </div>
            </div>
            <div>
              <div>
                <strong>{format(usage)}</strong>
                <small>Average AI tokens per attempt</small>
              </div>
            </div>
          </div>
          <section className="panel score-list">
            <div className="management-head">
              <div>
                <h2>Candidate scorecards</h2>
                <p>Showing {visible.length} of {selected.length}. Statistics and exports include all selected sessions.</p>
              </div>
              <div className="score-report-filters">
                <label>Search
                  <input type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Name, attempt ID or task" />
                </label>
                <label>Review queue
                  <select value={reviewFilter} onChange={e => setReviewFilter(e.target.value)}>
                    <option value="">All attempts</option><option value="pending">Integrity signals</option>
                    <option value="grading">Grading in progress</option><option value="failed">Grading failed</option>
                    <option value="retest">Retest issued</option><option value="reject">Rejected</option><option value="confirmed">Confirmed</option>
                    <option value="phone">Possible phone</option><option value="escalated">Escalated</option>
                  </select>
                </label>
              </div>
            </div>
            {selected.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Candidate</th>
                      <th>Status</th>
                      <th>Score</th>
                      <th>AI tokens</th>
                      <th>Estimated saved</th>
                    </tr>
                  </thead>
                  <tbody>
                    {!visible.length && <tr><td colSpan={5}>No attempts match this review filter.</td></tr>}
                    {visible.map((r) => (
                      <tr key={r.id}>
                        <td>
                          <button
                            className="candidate-link"
                            onClick={() => load(r.id)}
                          >
                            {r.candidate}
                          </button>
                          {r.retest_of && <Pill>Retest</Pill>}
                          {r.synthetic && <Pill>Synthetic</Pill>}
                          {!!r.escalations && <Pill tone="amber">{r.escalations} escalated</Pill>}
                          {!!r.pending_reviews && <Pill tone="amber">{r.pending_reviews} to review</Pill>}
                          {r.phone_review && <Pill tone="amber">Phone review</Pill>}
                          <small>{r.challenge.title}</small>
                          {r.report?.round_name && <small>{r.report.round_name}</small>}
                        </td>
                        <td>
                          <Pill tone={hasFinalScore(r) ? "green" : ""}>
                            {r.finalizing ? "Grading" : r.evaluation_error ? "Retry needed" : r.practice ? "Practice" : exclusion(r) || (hasFinalScore(r) ? "Confirmed" : r.review_required ? "Integrity pending" : stageName(r.stage))}
                          </Pill>
                        </td>
                        <td>
                          {exclusion(r) || r.stage === "disqualified" || r.evaluation_error || r.finalizing || r.stage === "setup" ? "—" :
                            <><strong>{format(r.score.total)}</strong> / 100{!r.practice && !hasFinalScore(r) && <small>Provisional</small>}</>}
                        </td>
                        <td>
                          <strong>{format(r.used)}</strong>
                          <small>of {format(r.challenge.budget)}</small>
                        </td>
                        <td>{format(r.saved)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="empty">Scorecards appear when someone starts an assessment.</p>
            )}
          </section>
          {!!complete.length && (
            <section className="panel comparison">
              <div className="management-head">
                <div>
                  <h2>Score and token usage</h2>
                  <p>Confirmed scores on a shared scale.</p>
                </div>
              </div>
              <div className="compare-grid">
                {complete.map((r) => (
                  <div key={r.id}>
                    <button
                      className="candidate-link"
                      onClick={() => load(r.id)}
                    >
                      {r.candidate}
                    </button>
                    <span title={format(r.score.total) + " points"}>
                      <i style={{ width: r.score.total + "%" }} />
                    </span>
                    <span title={format(r.used) + " tokens"}>
                      <i
                        style={{
                          width:
                            Math.min((r.used / r.challenge.budget) * 100, 100) +
                            "%",
                        }}
                      />
                    </span>
                    <small>
                      {format(r.score.total)} pts / {format(r.used)} tokens
                    </small>
                  </div>
                ))}
              </div>
              <p className="legend">
                <span /> Score <span /> Budget used
              </p>
            </section>
          )}
        </>
      )}
      {adjustment && (
        <Modal
          title={"Review " + adjustment.label.toLowerCase()}
          close={() => setAdjustment(undefined)}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void adjust();
            }}
          >
            <label>
              Rubric level
              <select
                value={level}
                onChange={(e) => setLevel(Number(e.target.value))}
              >
                <option value="0">Absent / 0 points</option>
                <option value="1">
                  Partial / {adjustment.maximum / 2} points
                </option>
                <option value="2">
                  Complete / {adjustment.maximum} points
                </option>
              </select>
            </label>
            <label>
              Reason for the adjustment
              <textarea
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                minLength={5}
                maxLength={500}
                required
                rows={3}
              />
            </label>
            <ErrorBox error={error} />
            <div className="modal-actions">
              <button className="btn primary">Save adjustment</button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}
