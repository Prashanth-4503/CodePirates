"use client";

import Image from "next/image";
import Link from "next/link";
import dynamic from "next/dynamic";
import {
  ArrowLeft, ArrowUpRight, Building2, Clipboard, FileCode2, Flag, Inbox, LayoutDashboard,
  LogOut, Plus, RefreshCw, Search, ShieldCheck, UsersRound,
} from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import "./operations-control.css";
import { DoodleLoading } from "./doodle-loading";
import { GoogleButton, googleMessages, startGoogle } from "./google-sign-in";
import { Logo } from "./identity";
import { clientStatus, OperationsOverview, OperationsUsers, type Client, type Dashboard } from "./operations-overview";
import { ErrorBox } from "./ui";
import { requestWhenReady, RequestError, type Challenge } from "./types";

const Admin = dynamic(() => import("./management").then((module) => module.Admin));
const OperatorCircuit = dynamic(() => import("./operator-circuit").then((module) => module.OperatorCircuit));
const PilotRequests = dynamic(() => import("./pilot-requests").then((module) => module.PilotRequests));
const sections = {
  overview: { label: "Overview", icon: LayoutDashboard, description: "Platform totals across all workspaces and independent practice." },
  pilots: { label: "Pilot requests", icon: Inbox, description: "Review team enquiries. Confirm the contact and organization before inviting an administrator." },
  workspaces: { label: "Workspaces", icon: Building2, description: "Set up client organizations and manage their first administrator invitations." },
  users: { label: "Users", icon: UsersRound, description: "See how registered accounts are distributed across platform roles." },
  assessments: { label: "Global assessments", icon: FileCode2, description: "Publish practice challenges for independent candidates." },
  circuit: { label: "Prompt Circuit", icon: Flag, description: "Manage race questions and control access to Prompt Circuit." },
};
type Section = keyof typeof sections;
type Invitation = { token: string; email_queued: boolean };
const formatSnapshot = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" });

function GlobalAssessments() {
  const [items, setItems] = useState<Challenge[]>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    requestWhenReady<Challenge[]>("/operations/challenges", { signal: controller.signal })
      .then(setItems)
      .catch((failure: Error) => {
        if (!controller.signal.aborted) setError(failure.message);
      });
    return () => controller.abort();
  }, []);
  if (items) return <Admin workspace="" initial={items} changed={() => {}} operator />;
  return error ? <ErrorBox error={error} /> : <DoodleLoading label="Loading global assessments…" />;
}

function OperatorSignIn({ loading, opening, error, signIn }: { loading: boolean; opening: boolean; error: string; signIn: () => void }) {
  return (
    <main className="ops-shell ops-entry">
      <header className="ops-topbar">
        <Logo />
        <Link className="ops-toplink" href="/"><ArrowLeft size={15} /> Back to ProofLoop</Link>
      </header>
      <div className="ops-entry-body">
        <section className="ops-signin" aria-labelledby="ops-signin-title">
          <div className="ops-signin-form">
            <span className="ops-entry-icon"><ShieldCheck size={22} aria-hidden="true" /></span>
            <div>
              <h1 id="ops-signin-title">ProofLoop Operations</h1>
              <p>Use your approved Google account to manage the ProofLoop platform.</p>
            </div>
            <ErrorBox error={error} />
            <div className="ops-signin-control">
              {loading ? <DoodleLoading label="Checking operator session…" /> : (
                <GoogleButton disabled={opening} onClick={signIn}>
                  {opening ? "Opening Google…" : "Continue with Google"}
                </GoogleButton>
              )}
            </div>
            <Link className="ops-signin-workspace" href="/workspace">Go to your workspace <ArrowUpRight size={14} /></Link>
          </div>
          <div className="ops-signin-art" aria-hidden="true">
            <Image src="/doodles/workbench.webp" alt="" width={564} height={360} sizes="(max-width: 700px) 1px, 350px" />
          </div>
        </section>
      </div>
    </main>
  );
}

const statuses = ["All", "Needs invitation", "Invitation pending", "Active"] as const;
type Filter = (typeof statuses)[number];

function WorkspaceTable({ clients, disabled, create, renew, filter, setFilter }: {
  filter: Filter; setFilter: (next: Filter) => void; clients: Client[]; disabled: boolean; create: () => void; renew: (client: Client) => void }) {
  const [query, setQuery] = useState("");
  const search = query.trim().toLowerCase();
  const visible = clients.filter((client) => (filter === "All" || clientStatus(client) === filter) &&
    `${client.organization} ${client.name}`.toLowerCase().includes(search));
  return (
    <section className="ops-card ops-workspaces" aria-labelledby="ops-workspace-list">
      <div className="ops-card-heading">
        <div><h2 id="ops-workspace-list">Client workspaces</h2><p role="status">Showing {visible.length} of {clients.length}</p></div>
        <button type="button" className="studio-btn accent" disabled={disabled} onClick={create}><Plus size={16} /> New workspace</button>
      </div>
      {clients.length > 0 && (
        <div className="ops-filters">
        <label className="ops-search">
          <Search size={17} aria-hidden="true" />
          <input type="search" aria-label="Search client workspaces" placeholder="Search organizations" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
        <select aria-label="Filter workspaces by status" value={filter} onChange={event => setFilter(event.target.value as Filter)}>
          {statuses.map(status => <option value={status} key={status}>{status === "All" ? "All statuses" : status}</option>)}
        </select>
        </div>
      )}
      {visible.length ? (
        <div className="dash-table-wrap" tabIndex={0} role="region" aria-label="Client workspace list">
          <table className="dash-table">
            <thead><tr><th>Organization</th><th>Status</th><th>Admins</th><th>Evaluators</th><th>Cohorts</th><th>Placement drives</th><th>Action</th></tr></thead>
            <tbody>{visible.map((client) => (
              <tr key={client.id}>
                <td><strong>{client.organization}</strong>{client.organization !== client.name && <small>{client.name}</small>}</td>
                <td><span className={`ops-status ${client.has_admin ? "active" : client.invite_expires ? "invited" : "waiting"}`}>{clientStatus(client)}</span>
                  {!client.has_admin && client.invite_expires && <small>Expires {formatSnapshot.format(client.invite_expires * 1000)} IST</small>}
                </td>
                <td data-field="Admins">{client.administrators}</td>
                <td data-field="Evaluators">{client.evaluators}</td>
                <td data-field="Cohorts">{client.cohorts}</td>
                <td data-field="Drives">{client.placements}</td>
                <td className={client.has_admin ? "ops-no-action" : ""}>{client.has_admin ? "—" :
                  <button className="table-link" type="button" disabled={disabled} onClick={() => renew(client)}
                    aria-label={`Renew invite for ${client.organization}`}>Renew invite</button>}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p className="ops-empty">{clients.length ? "No workspaces match these filters." : "Create a workspace to invite its first administrator."}</p>}
    </section>
  );
}

export function Operations() {
  const [section, setSection] = useState<Section>("overview");
  const [dashboard, setDashboard] = useState<Dashboard>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [renewal, setRenewal] = useState<Client>();
  const [invitation, setInvitation] = useState<{ link: string; queued: boolean }>();
  const [copied, setCopied] = useState(false);
  const [filter, setFilter] = useState<Filter>("All");

  useEffect(() => {
    function restore() {
      const key = location.hash.slice(1);
      setSection(Object.hasOwn(sections, key) ? key as Section : "overview");
    }
    restore();
    window.addEventListener("hashchange", restore);
    return () => window.removeEventListener("hashchange", restore);
  }, []);

  function navigate(key: Section, status: Filter = "All") {
    setError("");
    setFilter(status);
    setSection(key);
    if (location.hash !== "#" + key) location.hash = key;
    window.scrollTo(0, 0);
  }

  useEffect(() => {
    const controller = new AbortController();
    const code = new URLSearchParams(location.search).get("google");
    const loginError = code === "operator_denied"
      ? "That Google account has no ProofLoop operator access."
      : code ? googleMessages[code] || "Sign-in did not finish." : "";
    requestWhenReady<Dashboard>("/operations", { signal: controller.signal })
      .then(setDashboard)
      .catch((reason: RequestError) => {
        if (!controller.signal.aborted) setError(reason.status === 401 ? loginError : reason.message);
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, []);

  const reportError = useCallback((failure: unknown) => {
    if (failure === null) return setError("");
    if (failure instanceof RequestError && failure.status === 401) {
      setDashboard(undefined);
      setInvitation(undefined);
      setError("Your operator session expired. Sign in again to continue.");
    } else {
      setError((failure as Error).message);
    }
  }, []);

  async function refresh() {
    setBusy(true);
    setError("");
    try {
      setDashboard(await requestWhenReady<Dashboard>("/operations"));
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  async function signIn() {
    setBusy(true);
    setError("");
    try {
      await startGoogle("operator");
    } catch (failure) {
      setError((failure as Error).message);
      setBusy(false);
    }
  }

  async function signOut() {
    setBusy(true);
    setError("");
    try {
      await requestWhenReady("/operations/logout", { method: "POST" });
      location.replace("/operations");
    } catch (failure) {
      reportError(failure);
      setBusy(false);
    }
  }

  async function provision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    setInvitation(undefined);
    setCopied(false);
    try {
      const result = await requestWhenReady<Invitation>(
        renewal ? "/operations/clients/" + renewal.id + "/invite" : "/operations/clients",
        { method: "POST", data: { name: fields.get("name"), email: fields.get("email") } },
      );
      setInvitation({ link: location.origin + "/sign-up#invite=" + encodeURIComponent(result.token), queued: result.email_queued });
      setFormOpen(false);
      setRenewal(undefined);
      await refresh();
    } catch (failure) {
      reportError(failure);
    } finally {
      setBusy(false);
    }
  }

  function openForm(client?: Client) {
    setError("");
    setRenewal(client);
    setInvitation(undefined);
    setFormOpen(true);
    window.scrollTo(0, 0);
  }

  if (!dashboard) return <OperatorSignIn loading={loading} opening={busy} error={error} signIn={() => void signIn()} />;

  return (
    <main className="ops-shell ops-console">
      <header className="ops-topbar">
        <div className="ops-brand"><Logo /><span>Operations</span></div>
        <div className="ops-top-actions">
          <Link className="ops-toplink" href="/workspace">My workspace <ArrowUpRight size={14} /></Link>
          <button type="button" className="ops-toplink" disabled={busy} onClick={() => void signOut()}><LogOut size={16} /> End operator session</button>
        </div>
      </header>
      <div className="ops-layout">
        <aside className="ops-sidebar">
          <nav className="ops-sections" aria-label="Operations sections">
            {(Object.keys(sections) as Section[]).map((key) => {
              const { label, icon: Icon } = sections[key];
              return (
                <button key={key} type="button" aria-pressed={section === key} onClick={() => navigate(key)}>
                  <Icon size={17} aria-hidden="true" /> {label}
                </button>
              );
            })}
          </nav>
        </aside>
        <div className="ops-content">
          <div className="ops-page-heading">
            <div><h1>{sections[section].label}</h1><p>{sections[section].description}</p></div>
            {(section === "overview" || section === "users" || section === "workspaces") && (
              <div className="ops-freshness">
                <span aria-live="polite">{busy ? "Updating…" : "Updated " + formatSnapshot.format(dashboard.generated_at * 1000) + " IST"}</span>
                <button type="button" className="studio-btn quiet" disabled={busy} onClick={() => void refresh()}><RefreshCw size={15} /> Refresh</button>
              </div>
            )}
          </div>
          <ErrorBox error={error} />
          {section === "overview" && <OperationsOverview dashboard={dashboard} openWorkspaces={(status) => navigate("workspaces", status)} />}
          {section === "pilots" && <PilotRequests reportError={reportError} />}
          {section === "users" && <OperationsUsers dashboard={dashboard} />}
          {section === "assessments" && <GlobalAssessments />}
          {section === "circuit" && <OperatorCircuit />}
          {section === "workspaces" && (
            <div className="ops-workspace-stack">
              {formOpen && (
                <section className="ops-card ops-provision">
                  <div className="ops-card-heading">
                    <div><h2>{renewal ? `Renew invitation for ${renewal.name}` : "Create a client workspace"}</h2><p>{renewal ? "This replaces any unused administrator link. The new invitation expires in 24 hours." : "The first administrator receives a 24-hour invitation."}</p></div>
                  </div>
                  <form key={renewal?.id ?? "new"} className="drive-form-fields" onSubmit={provision}>
                    {!renewal && <label>Organization name<input name="name" required maxLength={100} autoFocus /></label>}
                    <label>Administrator work email<input name="email" type="email" autoComplete="off" required maxLength={254} autoFocus={!!renewal} /></label>
                    <div className="ops-actions">
                      <button className="studio-btn quiet" type="button" disabled={busy} onClick={() => { setFormOpen(false); setRenewal(undefined); }}>Cancel</button>
                      <button className="studio-btn accent" disabled={busy}>{busy ? "Saving…" : renewal ? "Renew invitation" : "Create workspace and invite"}</button>
                    </div>
                  </form>
                </section>
              )}
              {invitation && (
                <div className="ops-card ops-invitation" role="status">
                  <div className="team-invite">
                    <label>
                      {invitation.queued ? "Invitation email queued · Link valid for 24 hours" : "Share this private link · Valid for 24 hours"}
                      <input readOnly value={invitation.link} onFocus={(event) => event.currentTarget.select()} />
                    </label>
                    <button className="studio-btn quiet" type="button" onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(invitation.link);
                        setCopied(true);
                      } catch {
                        setError("Select and copy the invitation link.");
                      }
                    }}><Clipboard size={16} /> {copied ? "Copied" : "Copy invitation"}</button>
                    <button className="table-link" type="button" onClick={() => setInvitation(undefined)}>Dismiss link</button>
                  </div>
                </div>
              )}
              <WorkspaceTable clients={dashboard.clients} filter={filter} setFilter={setFilter} disabled={busy || formOpen} create={() => openForm()} renew={openForm} />
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
