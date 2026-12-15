"use client";

import { useCallback, useEffect, useState } from "react";
import { CircleAlert, IdCard, RefreshCw, ShieldCheck, Trash2, Wifi, WifiOff } from "lucide-react";
import { request, type ReviewedSession, type Session } from "./types";
import { ErrorBox, Pill } from "./ui";
import { DoodleLoading } from "./doodle-loading";
import "./proctoring-review.css";

type TimelineRow = {
  id: string; sequence?: number; kind: string; label: string; at: number; observed_at?: number | null;
  counted: boolean; warning?: number | null; voided: boolean; confidence?: number | null;
  milliseconds?: number | null; has_image: boolean; has_clip: boolean;
  reviews: { decision: string; reason: string; at: number; name: string }[];
};
type IdentityRecord = {
  state: "verified" | "review" | "approved" | "rejected"; reasons?: string[];
  face_distance?: number | null; liveness?: boolean; name_match?: boolean;
  review?: { name: string; at: number; reason: string };
};
type Appeal = { state: "open" | "upheld" | "overturned"; reason: string; at: number; resolution?: { name: string; reason: string; at: number } };
export type SecurityReport = {
  session_id: string; candidate?: string; candidate_email?: string; stage: string; state?: string;
  started?: number; ended?: number; warnings: number; warning_limit: number; voided_warnings: number;
  window_exits: number; offline_seconds: number; identity?: IdentityRecord | null; terminated: boolean;
  termination?: { reason?: string; at: number; warnings?: number } | null;
  by_kind: Record<string, { label: string; count: number; counted: boolean }>;
  timeline: TimelineRow[]; appeal?: Appeal | null; retention_days: number;
};
type LiveRow = {
  id: string; candidate?: string; candidate_email?: string; group?: string; stage: string; state?: string;
  warnings: number; warning_limit: number; identity?: string | null; deadline?: number; seen_at: number;
  connected: boolean; last_incident?: { kind: string; label: string; counted: boolean; at?: number } | null;
};

const clock = (seconds?: number | null) => seconds
  ? new Date(seconds * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", second: "2-digit" })
  : "—";
const duration = (ms?: number | null) => !ms ? "" : ms < 60_000 ? Math.round(ms / 1000) + " s" : Math.round(ms / 60_000) + " min";

function Evidence({ sessionId, incidentId, label }: { sessionId: string; incidentId: string; label: string }) {
  const [image, setImage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => () => { if (image) URL.revokeObjectURL(image); }, [image]);
  async function load() {
    setError("");
    try {
      const response = await fetch("/api/v1/evaluation/" + sessionId + "/incidents/" + incidentId + "/image",
        { cache: "no-store", signal: AbortSignal.timeout(10_000) });
      if (!response.ok) throw new Error("Unavailable or expired.");
      setImage(URL.createObjectURL(await response.blob()));
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  return (
    <figure className="identity-evidence">
      {image ? <img src={image} alt={label} width={220} /> : <button type="button" className="btn secondary small" onClick={load}>View {label.toLowerCase()}</button>}
      <figcaption>{label}</figcaption>
      <ErrorBox error={error} />
    </figure>
  );
}

/** Integrity summary, identity check-in, appeal resolution and evidence controls for one attempt. */
export function SecurityPanel({ detail, administrator, onChanged }: {
  detail: ReviewedSession;
  administrator: boolean;
  onChanged: (updated: ReviewedSession) => void;
}) {
  const [report, setReport] = useState<SecurityReport>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const revision = detail.session_revision;
  useEffect(() => {
    let current = true;
    request<SecurityReport>("/evaluation/" + detail.id + "/security-report")
      .then((next) => { if (current) setReport(next); })
      .catch((failure: Error) => { if (current) setError(failure.message); });
    return () => { current = false; };
  }, [detail.id, revision]);

  async function act(label: string, path: string, method: string, data?: unknown) {
    setBusy(label);
    setError("");
    try {
      const result = await request<ReviewedSession | { deleted: number }>("/evaluation/" + detail.id + path, { method, data });
      if ("id" in result) onChanged(result);
      else setReport(await request<SecurityReport>("/evaluation/" + detail.id + "/security-report"));
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy("");
    }
  }

  if (!report) return error ? <ErrorBox error={error} /> : <DoodleLoading label="Loading security report…" />;
  const identity = report.identity;
  const identityPhotos = detail.events.filter((row) => (row as { identity?: boolean }).identity && row.incident_id);
  const ended = ["complete", "expired", "disqualified"].includes(report.stage);
  const kinds = Object.entries(report.by_kind).sort((a, b) => b[1].count - a[1].count);
  return (
    <section className="integrity-report security-report">
      <h2><ShieldCheck size={18} /> Security report</h2>
      <p className="security-summary">
        <strong>{report.warnings}</strong> of {report.warning_limit} warnings used
        {report.voided_warnings > 0 && <> · {report.voided_warnings} removed after review</>}
        {" · "}{report.window_exits} window exits
        {report.offline_seconds > 0 && <> · offline {duration(report.offline_seconds * 1000)}</>}
      </p>
      {report.terminated && report.termination && (
        <p className="security-termination" role="status">
          <CircleAlert size={16} /> Terminated {clock(report.termination.at)} after {report.termination.warnings} violations. {report.termination.reason}
        </p>
      )}
      {kinds.length > 0 && (
        <ul className="security-kinds">
          {kinds.map(([kind, row]) => <li key={kind}><Pill tone={row.counted ? "amber" : "neutral"}>{row.count}</Pill> {row.label}</li>)}
        </ul>
      )}

      {identity && (
        <div className="security-identity">
          <h3><IdCard size={16} /> Identity · {identity.state === "verified" ? "verified automatically" : identity.state === "review" ? "needs check-in review" : identity.state}</h3>
          <p>Face match distance {identity.face_distance ?? "—"} (≤ 0.5 match, &gt; 0.6 different person) ·
            liveness {identity.liveness ? "passed" : "not passed"} · name on ID {identity.name_match ? "matched" : "not matched"}</p>
          {!!identity.reasons?.length && <p>{identity.reasons.join(". ")}.</p>}
          {identity.review && <p>{identity.review.name} · {clock(identity.review.at)} · {identity.review.reason}</p>}
          <div className="identity-pair">
            {identityPhotos.map((row) => <Evidence key={row.incident_id} sessionId={detail.id} incidentId={row.incident_id!} label={row.type} />)}
          </div>
          {(identity.state === "review" || identity.state === "verified") && (
            <form className="signal-review" onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              void act("identity", "/identity", "PUT", { decision: form.get("decision"), reason: form.get("reason") });
            }}>
              <label>Check-in decision<select name="decision" required defaultValue="">
                <option value="" disabled>Choose</option>
                <option value="approved">Approve: the face matches the ID</option>
                <option value="rejected">Reject: identity not verified</option>
              </select></label>
              <label>Reason<input name="reason" required minLength={5} maxLength={500} /></label>
              <button className="btn small" disabled={!!busy}>Save identity decision</button>
            </form>
          )}
        </div>
      )}

      {report.appeal && (
        <div className="security-appeal">
          <h3>Candidate appeal · {report.appeal.state}</h3>
          <blockquote>{report.appeal.reason}</blockquote>
          <p>Submitted {clock(report.appeal.at)}</p>
          {report.appeal.resolution && <p>{report.appeal.resolution.name} · {clock(report.appeal.resolution.at)} · {report.appeal.resolution.reason}</p>}
          {report.appeal.state === "open" && administrator && (
            <form className="signal-review" onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              void act("appeal", "/appeal", "PUT", { decision: form.get("decision"), reason: form.get("reason"), version: detail.session_revision });
            }}>
              <label>Outcome<select name="decision" required defaultValue="">
                <option value="" disabled>Choose</option>
                <option value="upheld">Uphold the outcome</option>
                <option value="overturned">Overturn and offer a retest</option>
              </select></label>
              <label>Reason<input name="reason" required minLength={8} maxLength={500} /></label>
              <button className="btn small" disabled={!!busy}>Resolve appeal</button>
            </form>
          )}
        </div>
      )}

      {report.timeline.length > 0 && (
        <details className="security-timeline" open={report.timeline.length <= 12}>
          <summary>Violation history · {report.timeline.length} events</summary>
          <table>
            <thead><tr><th>#</th><th>Observed</th><th>Event</th><th>Warning</th><th>Detail</th><th>Review</th></tr></thead>
            <tbody>
              {report.timeline.map((row) => (
                <tr key={row.id} data-voided={row.voided}>
                  <td>{row.sequence ?? ""}</td>
                  <td>{clock(row.observed_at ?? row.at)}{row.observed_at && row.at - row.observed_at > 2 ? ` (received +${Math.round(row.at - row.observed_at)} s)` : ""}</td>
                  <td>{row.label}</td>
                  <td>{row.counted ? (row.voided ? <s>{row.warning}</s> : row.warning) : "review only"}</td>
                  <td>{[row.confidence != null && `${Math.round(row.confidence * 100)}% confidence`, duration(row.milliseconds),
                    row.has_clip && "clip", row.has_image && "photo"].filter(Boolean).join(" · ")}</td>
                  <td>{row.voided ? "Removed as false alarm" : row.reviews.at(-1)?.decision ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>Clear an incident in the timeline below to remove its warning as a false positive.</p>
        </details>
      )}

      {administrator && ended && (
        <p className="security-retention">
          Evidence is deleted automatically {report.retention_days} days after capture.{" "}
          <button type="button" className="btn secondary small" disabled={!!busy} onClick={() => {
            if (window.confirm("Delete every photo and clip for this attempt now? This cannot be undone.")) void act("evidence", "/evidence", "DELETE");
          }}><Trash2 size={14} /> Delete evidence now</button>
        </p>
      )}
      <ErrorBox error={error} />
    </section>
  );
}

/** Live view of proctored attempts that currently hold a browser session. */
export function LiveProctoring({ onOpen }: { onOpen?: (id: string) => void }) {
  const [rows, setRows] = useState<LiveRow[]>();
  const [now, setNow] = useState(0);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const result = await request<{ now: number; attempts: LiveRow[] }>("/proctoring/live");
      setRows(result.attempts);
      setNow(result.now);
      setError("");
    } catch (failure) {
      setError((failure as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 5000);
    return () => window.clearInterval(timer);
  }, [load]);
  if (!rows) return error ? <ErrorBox error={error} /> : <DoodleLoading label="Loading live attempts…" />;
  const flagged = rows.filter((row) => row.warnings > 0 || row.identity === "review" || row.state === "paused").length;
  return (
    <section className="live-proctoring">
      <header>
        <h1>Live proctoring</h1>
        <p>{rows.length} attempts in progress or recently active · {flagged} need attention · refreshes every 5 seconds
          {" "}<button type="button" className="btn secondary small" onClick={() => void load()}><RefreshCw size={14} /> Refresh</button></p>
      </header>
      <ErrorBox error={error} />
      {rows.length === 0 ? <p>No proctored attempts are running right now.</p> : (
        <table>
          <thead><tr><th>Candidate</th><th>Group</th><th>Status</th><th>Warnings</th><th>Identity</th><th>Latest event</th><th>Connection</th><th /></tr></thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} data-attention={row.warnings >= row.warning_limit || row.state === "disqualified"}>
                <td>{row.candidate}{row.candidate_email && <small>{row.candidate_email}</small>}</td>
                <td>{row.group ?? "—"}</td>
                <td>{row.stage === "disqualified" ? <Pill tone="red">Terminated</Pill> : row.state === "paused" ? <Pill tone="amber">Paused</Pill> : row.stage === "setup" ? "System check" : <Pill tone="green">Active</Pill>}</td>
                <td>{row.warnings} / {row.warning_limit}</td>
                <td>{row.identity === "review" ? <Pill tone="amber">Review</Pill> : row.identity ?? "—"}</td>
                <td>{row.last_incident ? `${row.last_incident.label}${row.last_incident.at ? " · " + Math.max(0, Math.round((now - row.last_incident.at) / 60)) + " min ago" : ""}` : "—"}</td>
                <td>{row.connected ? <><Wifi size={14} /> Live</> : <><WifiOff size={14} /> {Math.round((now - row.seen_at))} s silent</>}</td>
                <td>{onOpen && <button type="button" className="btn secondary small" onClick={() => onOpen(row.id)}>Open</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** Lets a candidate contest a terminated or rejected attempt once. */
export function AppealForm({ sid, access, appeal, onSubmitted }: {
  sid: string;
  access: string;
  appeal?: { state: string; at: number };
  onSubmitted: (session: Session) => void;
}) {
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  if (appeal) {
    return <p role="status">{appeal.state === "open" ? "Your appeal was received and is waiting for an administrator."
      : appeal.state === "overturned" ? "Your appeal was accepted. A new invitation has been issued."
      : "Your appeal was reviewed and the outcome stands."}</p>;
  }
  return (
    <form className="appeal-form" onSubmit={async (event) => {
      event.preventDefault();
      const reason = String(new FormData(event.currentTarget).get("reason") || "");
      setSending(true);
      setError("");
      try {
        onSubmitted(await request<Session>(sid + "/appeal", { method: "POST", access, data: { reason } }));
      } catch (failure) {
        setError((failure as Error).message);
      } finally {
        setSending(false);
      }
    }}>
      <label>Think this was a mistake? Explain what happened. An administrator reviews the recorded evidence.
        <textarea name="reason" required minLength={20} maxLength={2000} rows={4} />
      </label>
      <button className="studio-btn" disabled={sending}>Submit appeal</button>
      <ErrorBox error={error} />
    </form>
  );
}
