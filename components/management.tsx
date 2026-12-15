"use client";

import { useEffect, useState, useRef } from "react";
import { SecurityPanel } from "./proctoring-review";
import {
  Download, Activity, CircleCheck, ListChecks, TriangleAlert, ArrowUpRight,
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
  RequestError,
  stageName,
  time,
} from "./types";
import { ErrorBox, Modal, Pill, ScoreTiles } from "./ui";
import "./assessment-proctor.css";
import { Pager, QueueTabs, pageSize, stamp } from "./staff-tools";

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
  administrator = false,
  initialAttempt,
}: {
  workspace: string;
  initial: Summary[];
  driveId?: string;
  administrator?: boolean;
  /** Opens this attempt's scorecard on arrival, e.g. from Live proctoring. */
  initialAttempt?: string;
}) {
  const query = driveId ? "?drive_id=" + encodeURIComponent(driveId) : "";
  const [records, setRecords] = useState(initial);
  const [detail, setDetail] = useState<ReviewedSession>();
  const [note, setNote] = useState("");
  const [editSaved, setEditSaved] = useState(false);
  const [error, setError] = useState("");
  const [source, setSource] = useState<ReportSource | "">("");
  const [index,setIndex] = useState(0);
  const [loadingId,setLoadingId] = useState("");
  const [stale,setStale] = useState(false);
  const scroll = useRef(0);
  const [order,setOrder] = useState("recent");
  const [groupId, setGroupId] = useState("");
  const [adjustment, setAdjustment] = useState<Evidence>();
  const [level, setLevel] = useState(0);
  const [reason, setReason] = useState("");
  const sourceRows = driveId || !source ? records : records.filter((row) => reportSource(row) === source);
  const scopedGroups = !driveId && (source === "cohort" || source === "placement");
  const groups = new Map<string, string>();
  if (scopedGroups) {
    for (const { report } of sourceRows) {
      if (report?.group_id && report.group_name)
        groups.set(report.group_id, report.group_name);
    }
  }
  const group = groupId;
  const selected = group
    ? sourceRows.filter((row) => row.report?.group_id === group)
    : sourceRows;
  const [reviewFilter, setReviewFilter] = useState("");
  const [search, setSearch] = useState("");
  const [accepting, setAccepting] = useState(false);
  function filter(value: string) { setIndex(0); setReviewFilter(value); }
  const live = (r: Summary) => ["setup","build","debug"].includes(r.stage) && !r.finalizing && !r.evaluation_error;
  // ID check-ins and open appeals block a candidate, so they always need attention.
  const attention = (r: Summary) => !!(r.evaluation_error || r.proctor?.identity === "review" || r.appeal_state === "open" ||
    (!r.decision && (r.review_required || r.pending_reviews || r.stage === "disqualified")));
  const visible = selected.filter(r =>
    [r.candidate,r.id,r.challenge.title,r.candidate_email,r.candidate_department,r.candidate_external_id,r.report?.group_name,r.report?.round_name]
      .some(v => v?.toLowerCase().includes(search.trim().toLowerCase())) &&
    (!reviewFilter || (reviewFilter === "attention" ? attention(r) : reviewFilter === "live" ? live(r) :
      reviewFilter === "pending" ? r.pending_reviews : reviewFilter === "phone" ? r.phone_review :
      reviewFilter === "failed" ? r.evaluation_error : reviewFilter === "grading" ? r.finalizing :
      reviewFilter === "reject" || reviewFilter === "retest" ? r.decision?.action === reviewFilter :
      reviewFilter === "confirmed" ? hasFinalScore(r) : reviewFilter === "disqualified" ? r.stage === "disqualified" : r.escalations)))
    .sort((a,b) => order === "name" ? a.candidate.localeCompare(b.candidate) :
      order === "tokens" ? b.used-a.used : order === "score" ?
        (hasFinalScore(b) ? b.score.total : -1)-(hasFinalScore(a) ? a.score.total : -1) : b.started-a.started);
  const page = Math.min(index,Math.max(0,Math.ceil(visible.length/pageSize)-1));
  const complete = selected.filter(hasFinalScore);
  const scoped = driveId || (source && (!scopedGroups || group));
  const current = records.find(row => row.id === detail?.id);
  const scopeName = driveId ? records[0]?.report?.round_name || records[0]?.report?.group_name || "Selected assessment"
    : groups.get(group) || (source ? reportSources[source] : "All assessment types");

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        const next = await request<Summary[]>("/evaluation" + query, {workspace,signal: controller.signal});
        if (!controller.signal.aborted) { setRecords(next); setStale(false); }
      } catch (failure) {
        if (controller.signal.aborted) return;
        if (failure instanceof RequestError && (failure.status === 401 || failure.status === 403)) {
          setRecords([]);
          setDetail(undefined);
          setAdjustment(undefined);
          location.reload();
          return;
        }
        setStale(true);
      }
      if (!controller.signal.aborted) timer = window.setTimeout(refresh,12000);
    }
    timer = window.setTimeout(refresh,12000);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [workspace, query]);

  const openId = detail?.id;
  const watchReview = detail && (detail.finalizing || detail.busy || detail.score.laya === "queued" || ["setup", "build", "debug"].includes(detail.stage));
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

  const opened = useRef("");
  useEffect(() => {
    if (!initialAttempt || opened.current === initialAttempt) return;
    opened.current = initialAttempt;
    void load(initialAttempt);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- open once per requested attempt
  }, [initialAttempt]);

  async function load(id: string) {
    if (loadingId) return;
    setLoadingId(id);
    setError("");
    try {
      const data = await request<ReviewedSession>("/evaluation/" + id, {
        workspace,
      });
      scroll.current = window.scrollY;
      setDetail(data);
      window.scrollTo(0,0);
      setNote(data.note || "");
      setEditSaved(false);
    } catch (failure) {
      setError((failure as Error).message);
    } finally { setLoadingId(""); }
  }
  async function download() {
    setError("");
    try {
      const params = new URLSearchParams(query);
      if (detail) params.set("attempt_id",detail.id);
      else if (!driveId && source) {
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
      link.download = detail ? "attempt-" + detail.id + ".xlsx" : "proofloop-scorecards.xlsx";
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
      const next = await request<ReviewedSession>("/evaluation/" + detail.id, {workspace});
      setDetail(previous => previous?.id === next.id && (previous.session_revision || 0) <= (next.session_revision || 0) ? next : previous);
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
      <div className="dash-heading staff-review-heading">
        <div>
          <h1>{detail ? detail.candidate : "Assessment reviews"}</h1>
          <p>
            {detail
              ? detail.challenge.title + " / " + stageName(detail.stage)
              : scopeName + " · " + selected.length + " attempts"}
          </p>
        </div>
        <div className="actions">
          {detail && (
            <button
              className="btn secondary"
              onClick={() => {setDetail(undefined);setError("");requestAnimationFrame(()=>window.scrollTo(0,scroll.current));}}
            >
              Back to scorecards
            </button>
          )}
          <button className="studio-btn accent" onClick={download} disabled={!detail && !selected.length}>
            <Download size={16} /> {detail ? "Export attempt" : "Export Excel (" + selected.length + ")"}
          </button>
        </div>
      </div>
      <ErrorBox error={error} />
      {stale && <p role="status">Refresh interrupted. Showing the last available list and retrying automatically.</p>}
      {detail ? (
        <>
          <section className="dash-card staff-record">
            <div className="staff-meta">
              <div><small>Candidate</small><strong>{detail.candidate_email || current?.candidate_email || detail.candidate}</strong>
                <small>{[detail.candidate_department || current?.candidate_department, detail.candidate_external_id || current?.candidate_external_id].filter(Boolean).join(" · ")}</small></div>
              <div><small>{reportSources[reportSource(detail.report ? detail : current || detail)]}</small>
                <strong>{(detail.report || current?.report)?.group_name || detail.challenge.title}</strong>
                <small>{(detail.report || current?.report)?.round_name}</small></div>
              <div><small>Started</small><strong>{stamp(detail.started)}</strong></div>
              <div><small>{detail.ended_at ? "Ended" : "Deadline"}</small><strong>{stamp(detail.ended_at || detail.deadline)}</strong></div>
            </div>
            <details>
              <summary>Task and code · {detail.turns.length} prompts · {detail.published_runs.length} test runs · {detail.revisions.length} {detail.revisions.length === 1 ? "revision" : "revisions"}</summary>
              <div className="staff-proof">
                <p>Attempt ID <code>{detail.id}</code></p>
                <h3>{detail.challenge.title} · v{detail.challenge.version} · {languageName(detail.challenge.language)}</h3>
                <p>{detail.challenge.description}</p>
                <p>{detail.model} · {format(detail.used)} of {format(detail.challenge.budget)} tokens</p>
                {detail.token_metrics && <p>{format(detail.token_metrics.input)} input · {format(detail.token_metrics.output)} output · {format(detail.token_metrics.cache_hits)} cached input tokens</p>}
                {detail.code && <><h3>Latest solution</h3><pre>{detail.code}</pre></>}
                {detail.adapter && <><h3>Debug adapter</h3><pre>{detail.adapter}</pre></>}
                {detail.revisions.map((rev,i) => <details key={rev.id}><summary>Revision {i+1} · {rev.source} · {stamp(rev.at)}</summary><pre>{[rev.code,rev.adapter].filter(Boolean).join("\n")}</pre></details>)}
              </div>
            </details>
          </section>
          {detail.proctor && (
            <section className="integrity-report">
              <h2>{detail.stage === "disqualified" ? "Assessment disqualified" : "Assessment integrity"}</h2>
              {detail.proctor.reason && <p>{detail.proctor.reason}</p>}
              <p>{detail.proctor.flags} of {detail.proctor.flag_limit} warnings · {detail.proctor.exits} tab switches or window exits</p>
              <p>{detail.pending_reviews ?? 0} awaiting review · {detail.escalations ?? 0} escalated</p>
              {detail.phone_review && <p><Pill tone="amber">Phone review</Pill> A camera check reported a possible phone.</p>}
              <p>{detail.events.filter(e => e.incident_id && !e.setup_photo && !e.counted).length} review signals · {detail.events.filter(e => e.has_clip).length} silent recordings · {detail.events.filter(e => e.setup_photo).length} setup photos</p>
              <p>Check the evidence in the timeline before deciding. Browser detections can be wrong. Media expires {detail.proctor.retention_days} days after capture.</p>
            </section>
          )}
          {detail.proctor && !workspace && (
            <SecurityPanel key={detail.id} detail={detail} administrator={administrator}
              onChanged={(updated) => setDetail(current => current?.id === updated.id ? updated : current)} />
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
          {detail.stage === "setup" || detail.completion_reason === "not_started" ? (
            <p className="phase-banner">Not scored yet. {detail.stage === "setup" ? "The candidate is completing the system check." : "The candidate did not start the test."}</p>
          ) : <div className="review-score">
            <div>
              <span>{exclusion(detail) || (detail.stage === "disqualified" ? "Disqualified" : hasFinalScore(detail) ? "Final score" : "Provisional score")}</span>
              <strong>
                {detail.stage === "disqualified" || detail.finalizing || detail.evaluation_error || exclusion(detail) ? "—" : <>{format(detail.score.total)} <small>/ 100</small></>}
              </strong>
            </div>
            <div>
              <span>AI tokens used · {format(detail.challenge.budget)} available at start</span>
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
          </div>}
          {!detail.finalizing && !detail.evaluation_error && !["setup","disqualified"].includes(detail.stage) && detail.completion_reason !== "not_started" && <ScoreTiles score={detail.score} />}
          <div className="review-grid">
            <section className="panel review-panel">
              <h2>Rubric evidence</h2>
              {!detail.score.rubric.length ? <p>No rubric evidence has been recorded yet.</p> : <p>Automatic rubric v{detail.score.version ?? 1} · {detail.score.laya === "queued" ? "Laya is checking partial credit in the background." :
                detail.score.laya === "unavailable" ? "Laya unavailable. Rubric points stand." :
                detail.score.rubric.filter(row => row.source === "Laya" || row.model_check === "supported").length + " evidence checks supported by Laya. The rubric sets points."}</p>}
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
                          <small>Visible to your review team. Clearing a counted incident removes its warning; the original record is kept.</small>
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
                        <strong>AI response · {turn.model}</strong>
                        <p>{turn.message}</p>
                        {turn.code && <details><summary>Proposed code</summary><pre>{turn.code}</pre></details>}
                        <p>{format(turn.usage.input)} input · {format(turn.usage.output)} output · {format(turn.usage.cached || 0)} cached input tokens</p>
                        <small>{turn.context.folded || 0} earlier turns compacted · {format(turn.context.saved)} estimated tokens saved</small>
                      </div>
                    )}
                    {run && (
                      <div className="event-body">
                        {run.counts.passed} / {run.counts.total} tests passed
                        {run.cases.map(test => <div className="staff-test" key={test.id}>
                          <strong>{test.passed ? "Passed" : "Failed"} · {test.name}</strong>
                          <p>Input <code>{json(test.args)}</code></p>
                          <p>Expected <code>{json(test.expected)}</code></p>
                          <p>{test.error ? "Error" : "Actual"} <code>{test.error || json(test.actual)}</code></p>
                        </div>)}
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
          <QueueTabs value={reviewFilter} choose={filter} items={[
            ["","All attempts",selected.length,ListChecks],
            ["live","In progress",selected.filter(live).length,Activity],
            ["attention","Needs attention",selected.filter(attention).length,TriangleAlert],
            ["confirmed","Confirmed",complete.length,CircleCheck],
          ]}/>
          <section className="dash-card staff-list">
            <div className="staff-toolbar">
              <input type="search" value={search} aria-label="Search attempts" onChange={e=>{setSearch(e.target.value);setIndex(0);}} placeholder="Candidate, email, ID, group or task"/>
              {!driveId && <select aria-label="Assessment type" value={source} onChange={e=>{setSource(e.target.value as ReportSource|"");setGroupId("");filter("");setSearch("");}}>
                <option value="">All sources</option>
                {Object.entries(reportSources).filter(([key]) => records.some(r=>reportSource(r)===key)).map(([key,label])=><option value={key} key={key}>{label}</option>)}
              </select>}
              {scopedGroups && <select aria-label="Report group" value={group} onChange={e=>{setGroupId(e.target.value);setIndex(0);}}>
                <option value="">{source==="placement" ? "All drives" : "All cohorts"}</option>
                {[...groups].map(([id,name])=><option value={id} key={id}>{name}</option>)}
              </select>}
              <select aria-label="Review queue" value={reviewFilter} onChange={e=>filter(e.target.value)}>
                <option value="">All statuses</option><option value="live">In progress</option><option value="attention">Needs attention</option>
                <option value="pending">Integrity signals</option><option value="grading">Grading</option><option value="failed">Grading failed</option>
                <option value="retest">Retest issued</option><option value="reject">Rejected</option><option value="confirmed">Confirmed</option>
                <option value="phone">Possible phone</option><option value="escalated">Escalated</option><option value="disqualified">Disqualified</option>
              </select>
              <select aria-label="Sort attempts" value={order} onChange={e=>{setOrder(e.target.value);setIndex(0);}}>
                <option value="recent">Newest first</option><option value="name">Name A–Z</option><option value="score">Top confirmed score</option><option value="tokens">Most tokens</option>
              </select>
            </div>
            <div className="staff-summary"><span role="status">{loadingId ? "Opening scorecard…" : visible.length+" of "+selected.length+" attempts"}</span>
              <span>{scoped && complete.length > 0 && <>Confirmed average {format(complete.reduce((sum,r)=>sum+r.score.total,0)/complete.length)} / 100 · </>}Excel includes the full selection before search and status filters.</span>
            </div>
            {visible.length ? <div className="dash-table-wrap">
              <table className="dash-table staff-table">
                <thead><tr><th>Candidate</th><th>Assessment</th><th>Status</th><th>Score</th><th>AI usage</th><th>Review</th></tr></thead>
                <tbody>{visible.slice(page*pageSize,(page+1)*pageSize).map(r => (
                  <tr key={r.id}>
                    <td data-label="Candidate"><strong>{r.candidate}</strong><small>{r.candidate_email}</small><small>{stamp(r.started)}</small></td>
                    <td data-label="Assessment"><strong>{r.challenge.title}</strong>
                      <small>{reportSources[reportSource(r)]}</small>
                      {r.report && ["placement","cohort"].includes(r.report.source) && <small>{[r.report.group_name,r.report.round_name].filter(Boolean).join(" · ")}</small>}
                    </td>
                    <td data-label="Status">
                      <Pill tone={hasFinalScore(r) ? "green" : attention(r) ? "amber" : ""}>
                        {r.finalizing ? "Grading" : r.evaluation_error ? "Retry needed" : r.practice ? "Practice" : exclusion(r) || (hasFinalScore(r) ? "Confirmed" : r.stage === "disqualified" ? "Disqualified" : r.review_required ? "Integrity pending" : stageName(r.stage))}
                      </Pill>
                      {!!r.pending_reviews && <small>{r.pending_reviews} to review</small>}
                      {!!r.escalations && <small>{r.escalations} escalated</small>}
                      {r.phone_review && <small>Possible phone</small>}
                      {r.proctor?.identity === "review" && <small>ID check-in waiting</small>}
                      {r.appeal_state === "open" && <small>Appeal open</small>}
                      {r.retest_of && <small>Retest</small>}
                    </td>
                    <td data-label="Score">{exclusion(r) || r.stage==="disqualified" || r.evaluation_error || r.finalizing || r.stage==="setup" || r.completion_reason==="not_started" ? "—" : <>
                      <strong>{format(r.score.total)}</strong> / 100{!hasFinalScore(r) && <small>{r.practice ? "Practice" : "Provisional"}</small>}</>}
                      {r.build_counts?.total ? <small>Build {r.build_counts.passed}/{r.build_counts.total}</small> : null}
                      {r.debug_counts?.total ? <small>Debug {r.debug_counts.passed}/{r.debug_counts.total}</small> : null}
                    </td>
                    <td data-label="AI usage"><strong>{format(r.used)}</strong> / {format(r.challenge.budget)}
                      <progress aria-label="Token budget used" value={r.used} max={r.challenge.budget || 1}/>
                      <small>{r.turn_count} prompts</small>
                    </td>
                    <td data-label="Review"><button className="table-link" aria-label={"Review "+r.candidate+" · "+r.challenge.title} disabled={!!loadingId} onClick={()=>void load(r.id)}>Open <ArrowUpRight size={15}/></button></td>
                  </tr>
                ))}</tbody>
              </table>
            </div> : <div className="dash-empty">{records.length ? <><p>No attempts match these filters.</p>
              <button className="table-link" onClick={()=>{setSource("");setGroupId("");filter("");setSearch("");}}>Clear filters</button></> :
              <p>Scorecards will appear when a candidate starts. Check the assessment schedule for invitations.</p>}</div>}
            <Pager page={page} count={visible.length} change={setIndex}/>
          </section>
          {!!scoped && !!complete.length && (
            <section className="panel comparison">
              <div className="management-head">
                <div>
                  <h2>Score and token usage</h2>
                  <p>Confirmed scores for {scopeName} · {format(complete.reduce((sum,r)=>sum+r.used,0)/complete.length)} tokens per confirmed attempt on average.</p>
                </div>
              </div>
              <details className="staff-comparison"><summary>Compare {complete.length} confirmed attempts</summary>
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
              </p></details>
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
