"use client";

import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { DoodleLoading } from "./doodle-loading";
import { audiences } from "./pilot-options";
import { requestWhenReady } from "./types";
import "./pilot-requests.css";

const states = { new: "New", contacted: "Contacted", closed: "Closed" };
type Status = keyof typeof states;
type Pilot = {
  id: string;
  email: string;
  organization: string;
  audience: keyof typeof audiences;
  size_band: string;
  created: number;
  version: number;
};
type Page = { items: Pilot[]; more: boolean };

export function PilotRequests({ reportError }: { reportError: (error: unknown) => void }) {
  const [filter, setFilter] = useState<{ status: Status; offset: number }>({ status: "new", offset: 0 });
  const [page, setPage] = useState<Page>();
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setPage(undefined);
    setBusy(true);
    requestWhenReady<Page>(`/operations/pilots?status=${filter.status}&offset=${filter.offset}`, { signal: controller.signal })
      .then(setPage)
      .catch(error => { if (!controller.signal.aborted) reportError(error); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [filter, reportError]);

  function browse(status: Status, offset = 0) {
    setMessage("");
    reportError(null);
    setFilter({ status, offset });
  }

  async function move(pilot: Pilot, status: Status) {
    setBusy(true);
    try {
      await requestWhenReady(`/operations/pilots/${pilot.id}`, {
        method: "PUT", data: { status, version: pilot.version },
      });
      browse(filter.status, page?.items.length === 1 ? 0 : filter.offset);
      setMessage(`${pilot.organization} moved to ${states[status]}.`);
    } catch (error) {
      setMessage("");
      reportError(error);
      setBusy(false);
    }
  }

  return (
    <section className="ops-card pilot-inbox">
      <div className="pilot-toolbar">
        <label>Show
          <select disabled={busy} value={filter.status} onChange={event => browse(event.target.value as Status)}>
            {Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <button className="studio-btn quiet" disabled={busy} onClick={() => browse(filter.status)}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>
      <p className="ops-meta">Contacts are unverified. Changing a status sends no email and grants no access.</p>
      <p role="status">{message}</p>
      {!page && busy && <DoodleLoading label="Loading pilot requests…" />}
      {page?.items.length === 0 && <p className="ops-empty">No requests in this view.</p>}
      {page?.items.map(pilot => (
        <article key={pilot.id}>
          <div>
            <h2>{pilot.organization}</h2>
            <p>{pilot.email}</p>
            <p className="ops-meta">{audiences[pilot.audience]} · {pilot.size_band} people · {new Date(pilot.created * 1000).toLocaleDateString()}</p>
          </div>
          <div className="pilot-actions">
            {(Object.keys(states) as Status[]).filter(key => key !== filter.status).map(key => (
              <button key={key} disabled={busy} className="studio-btn quiet" onClick={() => void move(pilot, key)}>
                {key === "new" ? "Reopen" : key === "contacted" ? "Mark contacted" : "Close"}
              </button>
            ))}
          </div>
        </article>
      ))}
      {page && (page.more || filter.offset > 0) && (
        <div className="pilot-toolbar">
          <button className="studio-btn quiet" disabled={busy || !filter.offset} onClick={() => browse(filter.status)}>First page</button>
          <button className="studio-btn quiet" disabled={busy || !page.more} onClick={() => browse(filter.status, filter.offset + page.items.length)}>Next page</button>
        </div>
      )}
    </section>
  );
}
