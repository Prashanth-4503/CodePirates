"use client";

import Link from "next/link";
import { DoodleLoading } from "./doodle-loading";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  CalendarDays,
  CircleCheck,
  Mail,
  Activity,
  ListChecks,
  CalendarPlus,
  Check,
  ChevronRight,
  Clock3,
  Copy,
  FileSpreadsheet,
  Layers3,
  Plus,
  QrCode,
  UploadCloud,
  UsersRound,
} from "lucide-react";
import { QueueTabs, Pager, pageSize, stamp } from "./staff-tools";
import { ErrorBox, Modal } from "./ui";
import { languageName, request, RequestError, type Challenge } from "./types";

type Drive = {
  id: string;
  name: string;
  full_duration?: boolean;
  opens: number;
  closes: number;
  status: "scheduled" | "open" | "closed";
  status_counts?: Record<string, number>;
  count: number;
  started: number;
  completed: number;
  challenges: { id: string; title: string }[];
};
type Candidate = {
  name: string;
  email: string;
  department: string;
  external_id: string;
};
type Invite = Candidate & {
  code: string;
  challenge_id: string;
  status: string;
};
type DriveDetail = Drive & { roster: Invite[] };
type Roster = { count: number; sample: Candidate[] };
type View =
  { kind: "list" } | { kind: "create" } | { kind: "drive"; id: string };

const date = (seconds: number) =>
  new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(seconds * 1000));

function localInput(value: Date) {
  const local = new Date(value.getTime() - value.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

function Status({ value }: { value: string }) {
  return (
    <span className={"dash-status " + value}>
      <i />
      {(
        {
          scheduled: "Scheduled",
          open: "Open",
          closed: "Closed",
          invited: "Invited",
          setup: "System check",
          started: "In progress",
          complete: "Complete",
          rejected: "Rejected", retest: "Retest issued",
          expired: "Expired",
          disqualified: "Disqualified",
        } as Record<string, string>
      )[value] || value}
    </span>
  );
}

type IndividualAssessment = Drive & { candidate?: string; candidate_email?: string };

function inviteStatus(item: IndividualAssessment) {
  const state = Object.keys(item.status_counts || {}).find(k => item.status_counts?.[k]);
  if (state && state !== "invited") return state;
  return item.completed ? "complete" : item.started ? "started" : item.status === "closed" ? "expired" : "invited";
}

export function AssessmentInvitations({
  onReview, administrator,
}: {
  administrator: boolean;
  onReview: (id: string, title: string) => void;
}) {
  const [items, setItems] = useState<IndividualAssessment[]>();
  const [kind, setKind] = useState<"individual" | "drives">("individual");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [index, setIndex] = useState(0);
  const drives = kind === "drives";
  function filter(value: string) { setStatus(value); setIndex(0); }
  const state = (item: IndividualAssessment) => drives ? item.status : inviteStatus(item);
  const matches = (item: IndividualAssessment, id: string) => !id || (id === "live" ? ["started","setup"].includes(state(item)) : state(item) === id);
  const count = (id: string) => (items || []).filter(item => matches(item,id)).length;
  const rows = (items || []).filter(item => matches(item,status) &&
    [item.candidate, item.candidate_email, item.name, ...item.challenges.map(c => c.title)]
      .some(label => label?.toLowerCase().includes(search.trim().toLowerCase())));
  const page = Math.min(index, Math.max(0,Math.ceil(rows.length / pageSize)-1));
  const [invite, setInvite] = useState<{
    drive: DriveDetail;
    recipient: Invite;
    origin: string;
  }>();
  const [form, setForm] = useState(false);
  const [error, setError] = useState("");

  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(value => value + 1);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function sync() {
      try {
        const results = await request<IndividualAssessment[]>(drives ? "/drives" : "/assessments", {signal: controller.signal});
        if (!controller.signal.aborted) { setItems(results); setError(""); }
      } catch (failure) {
        if (controller.signal.aborted) return;
        if (failure instanceof RequestError && (failure.status === 401 || failure.status === 403)) {
          setItems(undefined);
          setInvite(undefined);
          location.reload();
          return;
        }
        setError((failure as Error).message);
      }
      if (!controller.signal.aborted) timer = window.setTimeout(sync, 20000);
    }
    void sync();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [drives,revision]);

  async function showInvite(id: string) {
    setError("");
    try {
      const drive = await request<DriveDetail>("/drives/" + id);
      const recipient = drive.roster[0];
      if (recipient) setInvite({ drive, recipient, origin: location.origin });
    } catch (failure) {
      setError((failure as Error).message);
    }
  }

  return (
    <>
      <div className="dash-heading">
        <div>
          <h1>Assessments</h1>
          <p>Track invitations and placement drives. <Link href="/workspace?view=training">View training cohorts</Link></p>
        </div>
        {administrator && <div className="author-actions">
          {drives ? <Link className="studio-btn accent" href="/workspace?view=drives">Manage drives <ArrowRight size={16}/></Link> : <>
            <Link className="studio-btn quiet" href="/workspace?view=challenges">Challenges</Link>
            <button className="studio-btn accent" onClick={() => setForm(true)}><Plus size={18}/> Invite a candidate</button>
          </>}
        </div>}
      </div>
      <div className="staff-switch" role="group" aria-label="Assessment schedule">
        {(["individual","drives"] as const).map(value => <button key={value} aria-pressed={kind === value} onClick={() => {
          if (kind === value) return;
          setKind(value); setItems(undefined); setSearch(""); setError(""); filter("");
        }}>{value === "individual" ? "Individual invitations" : "Placement drives"}</button>)}
      </div>
      <ErrorBox error={error}/>
      {items && <QueueTabs value={status} choose={filter} items={drives ? [
        ["","All drives",items.length,Layers3],["scheduled","Scheduled",count("scheduled"),CalendarDays],
        ["open","Open now",count("open"),Activity],["closed","Closed",count("closed"),CircleCheck],
      ] : [
        ["","All invitations",items.length,ListChecks],["invited","Awaiting start",count("invited"),Mail],
        ["live","In progress",count("live"),Activity],["complete","Completed",count("complete"),CircleCheck],
      ]}/>}
      <section className="dash-card staff-list">
        <div className="staff-toolbar">
          <div><h2>{drives ? "Drive schedule" : "Candidate assessments"}</h2>
            {items && <small>{rows.length} of {items.length} · Times shown in {Intl.DateTimeFormat().resolvedOptions().timeZone}</small>}</div>
          <input aria-label="Search assessments" type="search" value={search} placeholder={drives ? "Drive or challenge" : "Name, email or challenge"}
            onChange={e=>{setSearch(e.target.value);setIndex(0);}}/>
          <select aria-label="Assessment status" value={status} onChange={e=>filter(e.target.value)}>
            <option value="">All statuses</option>
            {(drives ? ["scheduled","open","closed"] : ["invited","live","setup","started","complete","expired","disqualified","rejected","retest"]).map(s =>
              <option key={s} value={s}>{({live:"In progress",setup:"System check",started:"Taking test",retest:"Retest issued"} as Record<string,string>)[s] || s[0].toUpperCase()+s.slice(1)}</option>)}
          </select>
        </div>
        {!items ? <div className="dash-empty">{error ? <button className="studio-btn quiet" onClick={refresh}>Retry</button> : <DoodleLoading label="Loading assessments…"/>}</div>
        : rows.length ? <>
          <div className="dash-table-wrap"><table className="dash-table staff-table">
            <thead><tr><th>{drives ? "Drive" : "Candidate"}</th><th>{drives ? "Completion" : "Challenge"}</th>
              <th>Access window</th><th>Status</th><th>Actions</th></tr></thead>
            <tbody>{rows.slice(page*pageSize,(page+1)*pageSize).map(item =>
              <tr key={item.id}>
                <td data-label={drives ? "Drive" : "Candidate"}><strong>{drives ? item.name : item.candidate}</strong>
                  <small>{drives ? item.challenges.map(c => c.title).join(" · ") : item.candidate_email}</small></td>
                <td data-label={drives ? "Completion" : "Challenge"}>{drives ? <>
                  <strong>{item.completed} / {item.count}</strong>
                  <progress max={item.count || 1} value={item.completed} aria-label="Completed assessments"/>
                  <small>{item.started} started</small></> : item.name}</td>
                <td data-label="Access window">{stamp(item.opens)}<small>Until {stamp(item.closes)}</small></td>
                <td data-label="Status"><Status value={state(item)}/></td>
                <td data-label="Actions"><div className="staff-actions">
                  {administrator && !drives && <button className="table-link" onClick={() => void showInvite(item.id)}><QrCode size={15}/> View invite</button>}
                  {item.started || item.completed || !["invited","scheduled","expired"].includes(state(item)) ?
                    <button className="table-link" onClick={()=>onReview(item.id,item.candidate || item.name)}>Scorecards <ChevronRight size={15}/></button>
                    : <small>No attempts yet</small>}
                </div></td>
              </tr>)}</tbody>
          </table></div>
          <Pager page={page} change={setIndex} count={rows.length}/>
        </> : <div className="dash-empty">
          <h3>{items.length ? "No matches" : drives ? "No placement drives scheduled" : "No individual invitations yet"}</h3>
          {items.length ? <button className="table-link" onClick={()=>{filter("");setSearch("");}}>Clear filters</button> :
            <p>{administrator ? "Use the action above to get started." : "Scheduled assessments appear here when an administrator creates them."}</p>}
        </div>}
      </section>
      {form && (
        <CandidateInviteForm
          close={() => setForm(false)}
          onCreated={(id) => {
            setForm(false);
            void refresh();
            void showInvite(id);
          }}
        />
      )}
      {invite && (
        <InviteDialog
          drive={invite.drive}
          invite={invite.recipient}
          origin={invite.origin}
          close={() => setInvite(undefined)}
        />
      )}
    </>
  );
}

function CandidateInviteForm({
  close,
  onCreated,
}: {
  close: () => void;
  onCreated: (id: string) => void;
}) {
  const [challenges, setChallenges] = useState<Challenge[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    request<Challenge[]>("/admin/challenges")
      .then((rows) => setChallenges(rows.filter((row) => row.published)))
      .catch((failure: Error) => setError(failure.message));
  }, []);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const result = await request<Drive>("/assessments", {
        method: "POST",
        data: Object.fromEntries(values),
      });
      onCreated(result.id);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="Invite a candidate" close={close}>
      <form className="drive-form-fields" onSubmit={create}>
        <label>
          Candidate name
          <input name="name" autoComplete="name" maxLength={80} required />
        </label>
        <label>
          Email address
          <input
            name="email"
            type="email"
            autoComplete="email"
            maxLength={254}
            required
          />
        </label>
        <label>
          Challenge
          <select name="challenge_id" required disabled={!challenges?.length}>
            <option value="">
              {!challenges
                ? "Loading published challenges…"
                : challenges.length
                  ? "Choose a challenge"
                  : "No published challenges"}
            </option>
            {challenges?.map((item) => (
              <option key={item.id} value={item.id}>
                {item.title} · {item.minutes} min
              </option>
            ))}
          </select>
        </label>
        <p>
          The link is valid immediately for seven days. The assessment timer
          starts when the candidate begins.
        </p>
        <ErrorBox error={error} />
        <button
          className="studio-btn accent"
          disabled={busy || !challenges?.length}
        >
          {busy ? "Creating…" : "Create invitation"} <ArrowRight size={17} />
        </button>
      </form>
    </Modal>
  );
}

export function PlacementDrives({
  onReview,
  emailMode,
}: {
  onReview: (id: string, title: string) => void;
  emailMode?: "disabled" | "test" | "live";
}) {
  const [view, setView] = useState<View>({ kind: "list" });
  const [drives, setDrives] = useState<Drive[]>();
  const [error, setError] = useState("");
  const refresh = useCallback(
    () =>
      request<Drive[]>("/drives")
        .then((items) => {
          setDrives(items);
          setError("");
        })
        .catch((failure: Error) => setError(failure.message)),
    [],
  );

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(refresh, 20_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  if (view.kind === "create")
    return (
      <DriveForm
        onBack={() => setView({ kind: "list" })}
        onCreated={(id) => {
          void refresh();
          setView({ kind: "drive", id });
        }}
      />
    );
  if (view.kind === "drive")
    return (
      <DriveOverview
        id={view.id}
        onBack={() => setView({ kind: "list" })}
        onReview={onReview}
      />
    );

  const invited = drives?.reduce((total, drive) => total + drive.count, 0) ?? 0;
  const completed =
    drives?.reduce((total, drive) => total + drive.completed, 0) ?? 0;

  return (
    <>
      <div className="dash-heading">
        <div>
          <h1>Placement drives</h1>
          <p>Schedule assessments and manage access for each hiring batch.</p>
          {emailMode === "test" && (
            <p>Email is in test mode. Reminders go to the test inbox only.</p>
          )}
          {emailMode === "live" && (
            <p>
              ProofLoop sends QR invitations 15 minutes before the assessment opens so candidates can check their devices.
            </p>
          )}
        </div>
        <button
          className="studio-btn accent"
          onClick={() => setView({ kind: "create" })}
        >
          <Plus size={18} /> New placement drive
        </button>
      </div>
      <div className="dash-stats">
        <div>
          <span>
            <CalendarDays size={16} /> Drives
          </span>
          <strong>{drives?.length ?? "—"}</strong>
        </div>
        <div>
          <span>
            <UsersRound size={16} /> Invited candidates
          </span>
          <strong>{drives ? invited : "—"}</strong>
        </div>
        <div>
          <span>
            <Check size={16} /> Completed assessments
          </span>
          <strong>{drives ? completed : "—"}</strong>
        </div>
      </div>
      <ErrorBox error={error} />
      <section className="dash-card" aria-label="Drive schedule">
        <div className="dash-card-title">
          <h2>Drive schedule</h2>
          {drives && (
            <span>
              {drives.length} {drives.length === 1 ? "drive" : "drives"}
            </span>
          )}
        </div>
        {!drives ? (
          <div className="dash-empty">
            {error ? (
              <p>Drive schedule unavailable.</p>
            ) : (
              <DoodleLoading label="Loading your drive schedule…" />
            )}
            {error && (
              <button
                className="studio-btn quiet"
                onClick={() => void refresh()}
              >
                Retry
              </button>
            )}
          </div>
        ) : drives.length ? (
          <div className="dash-table-wrap">
            <table className="dash-table">
              <thead>
                <tr>
                  <th>Drive name</th>
                  <th>Opens</th>
                  <th>Candidates</th>
                  <th>Status</th>
                  <th aria-label="Details" />
                </tr>
              </thead>
              <tbody>
                {drives.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <button
                        className="table-link"
                        onClick={() => setView({ kind: "drive", id: item.id })}
                      >
                        {item.name}
                      </button>
                    </td>
                    <td>{date(item.opens)}</td>
                    <td>{item.count}</td>
                    <td>
                      <Status value={item.status} />
                    </td>
                    <td>
                      <button
                        className="dash-icon"
                        aria-label={"View " + item.name}
                        onClick={() => setView({ kind: "drive", id: item.id })}
                      >
                        <ChevronRight size={17} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="dash-empty">
            <span className="empty-symbol">
              <CalendarPlus size={25} />
            </span>
            <h3>Schedule your first drive</h3>
            <p>
              Import a roster, pick a challenge pool, and set the check-in
              window.
            </p>
            <button
              className="studio-btn quiet"
              onClick={() => setView({ kind: "create" })}
            >
              Set up a drive <ArrowRight size={17} />
            </button>
          </div>
        )}
      </section>
    </>
  );
}

function DriveForm({
  onBack,
  onCreated,
}: {
  onBack: () => void;
  onCreated: (id: string) => void;
}) {
  const [challenges, setChallenges] = useState<Challenge[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [file, setFile] = useState<File>();
  const [roster, setRoster] = useState<Roster>();
  const [previewing, setPreviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [rosterError, setRosterError] = useState("");
  const [times] = useState(() => {
    const start =
      Math.ceil((Date.now() + 60 * 60_000) / (15 * 60_000)) * (15 * 60_000);
    return {
      opens: localInput(new Date(start)),
      closes: localInput(new Date(start + 90 * 60_000)),
    };
  });
  useEffect(() => {
    request<Challenge[]>("/admin/challenges")
      .then((rows) => {
        const ready = rows.filter((row) => row.published);
        setChallenges(ready);
        setSelected(ready.slice(0, 20).map((row) => row.id));
      })
      .catch((failure: Error) => setError(failure.message));
  }, []);

  async function upload(value?: File) {
    if (!value || previewing) return;
    setRosterError("");
    setRoster(undefined);
    setFile(undefined);
    if (!value.name.toLowerCase().endsWith(".xlsx") || value.size > 3_000_000) {
      setRosterError("Choose an .xlsx workbook under 3 MB.");
      return;
    }
    setPreviewing(true);
    try {
      const form = new FormData();
      form.append("file", value);
      setRoster(
        await request<Roster>("/drives/preview", {
          method: "POST",
          data: form,
        }),
      );
      setFile(value);
    } catch (failure) {
      setRosterError((failure as Error).message);
    } finally {
      setPreviewing(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !roster || !selected.length) return;
    setBusy(true);
    setError("");
    try {
      const values = new FormData(event.currentTarget);
      for (const field of ["opens", "closes"]) {
        values.set(field, new Date(String(values.get(field))).toISOString());
      }
      values.append("file", file);
      selected.forEach((id) => values.append("challenge_ids", id));
      const result = await request<Drive>("/drives", {
        method: "POST",
        data: values,
      });
      onCreated(result.id);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button className="dash-back" onClick={onBack}>
        <ArrowLeft size={16} /> Placement drives
      </button>
      <div className="dash-heading">
        <div>
          <h1>New placement drive</h1>
          <p>
            Choose when candidates can check in and which problems they can
            receive.
          </p>
        </div>
      </div>
      <form className="drive-form" onSubmit={create}>
        <section className="dash-card">
          <div className="dash-card-title">
            <h2>
              <CalendarDays size={17} /> Schedule
            </h2>
          </div>
          <div className="drive-form-fields">
            <label>
              Drive name
              <input
                name="name"
                placeholder="e.g. Graduate engineering intake"
                maxLength={100}
                required
              />
            </label>
            <div className="drive-time-grid">
              <label>
                Assessment opens
                <input
                  type="datetime-local"
                  name="opens"
                  defaultValue={times.opens}
                  required
                />
              </label>
              <label>
                Start before
                <input
                  type="datetime-local"
                  name="closes"
                  defaultValue={times.closes}
                  required
                />
              </label>
            </div>
            <small>
              Times are in {Intl.DateTimeFormat().resolvedOptions().timeZone}.
              System checks open 15 minutes early. Anyone who starts before the cutoff gets the full challenge time, even after the window closes.
            </small>
          </div>
        </section>
        <section className="dash-card">
          <div className="dash-card-title">
            <h2>
              <FileSpreadsheet size={17} /> Candidate roster
            </h2>
            <a className="dash-inline" href="/api/v1/drives/template.xlsx">
              Download template <ArrowDownToLine size={14} />
            </a>
          </div>
          <div className="drive-form-fields">
            <label
              className="upload-zone"
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => {
                event.preventDefault();
                void upload(event.dataTransfer.files[0]);
              }}
            >
              <UploadCloud size={22} />
              <strong>
                {previewing
                  ? "Reading workbook…"
                  : file
                    ? file.name
                    : "Choose or drop an Excel workbook"}
              </strong>
              <span>.xlsx · up to 500 candidates and 3 MB</span>
              <input
                type="file"
                accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                disabled={previewing}
                onChange={(event) => {
                  void upload(event.currentTarget.files?.[0]);
                  event.currentTarget.value = "";
                }}
              />
            </label>
            <ErrorBox error={rosterError} />
            {roster && (
              <div className="roster-preview">
                <strong>
                  <Check size={16} /> {roster.count}{" "}
                  {roster.count === 1 ? "candidate" : "candidates"} ready
                </strong>
                <ul>
                  {roster.sample.map((item) => (
                    <li key={item.email}>
                      <span>{item.name}</span>
                      <small>{item.email}</small>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </section>
        <section className="dash-card challenge-pool">
          <div className="dash-card-title">
            <h2>
              <Layers3 size={17} /> Challenge pool
            </h2>
            <span>{selected.length} selected</span>
          </div>
          <div className="drive-form-fields">
            <p>
              Each candidate receives one randomly assigned challenge.
              Assignments are spread evenly across the pool.
            </p>
            {challenges.length ? (
              challenges.map((item) => (
                <label className="pool-choice" key={item.id}>
                  <input
                    type="checkbox"
                    checked={selected.includes(item.id)}
                    onChange={(event) =>
                      setSelected(
                        event.target.checked
                          ? [...selected, item.id]
                          : selected.filter((id) => id !== item.id),
                      )
                    }
                  />
                  <strong>{item.title}</strong>
                  <span>
                    {languageName(item.language)} · {item.minutes} min
                  </span>
                </label>
              ))
            ) : (
              <small>
                {error
                  ? "Challenge pool unavailable."
                  : "No published challenges available."}
              </small>
            )}
          </div>
        </section>
        <div className="drive-form-submit">
          <ErrorBox error={error} />
          <button className="studio-btn quiet" type="button" onClick={onBack}>
            Cancel
          </button>
          <button
            className="studio-btn accent"
            disabled={busy || previewing || !roster || !selected.length}
          >
            <CalendarPlus size={17} /> {busy ? "Scheduling…" : "Schedule drive"}
          </button>
        </div>
      </form>
    </>
  );
}

function DriveOverview({
  id,
  onBack,
  onReview,
}: {
  id: string;
  onBack: () => void;
  onReview: (id: string, title: string) => void;
}) {
  const [drive, setDrive] = useState<DriveDetail>();
  const [error, setError] = useState("");
  const [origin, setOrigin] = useState("");
  const [invite, setInvite] = useState<Invite>();
  const refresh = useCallback(
    () =>
      request<DriveDetail>("/drives/" + id)
        .then((item) => {
          setDrive(item);
          setError("");
        })
        .catch((failure: Error) => setError(failure.message)),
    [id],
  );
  useEffect(() => {
    setOrigin(location.origin);
    void refresh();
    const timer = window.setInterval(refresh, 15_000);
    return () => window.clearInterval(timer);
  }, [refresh]);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [preparing, setPreparing] = useState(false);
  const [report, setReport] = useState<{
    model: string; runner: string; database: string; cases: number; seconds: number; seats: number;
    provider: boolean; email: string; latest_start: number;
  }>();
  async function rehearse() {
    if (preparing) return;
    setPreparing(true);
    setReport(undefined);
    setCheckError("");
    try {
      setReport(await request<NonNullable<typeof report>>("/drives/" + id + "/readiness", { method: "POST" }));
    } catch (failure) {
      setCheckError((failure as Error).message);
    } finally {
      setPreparing(false);
    }
  }
  const [checkError, setCheckError] = useState("");
  const [transfer, setTransfer] = useState<Invite>();
  const [reason, setReason] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [transferError, setTransferError] = useState("");
  async function replaceLink() {
    if (!transfer || replacing) return;
    setReplacing(true);
    try {
      const { code } = await request<{code:string}>("/drives/" + id + "/reissue", {
        method: "POST", data: { code: transfer.code, reason: reason.trim() },
      });
      setTransfer(undefined);
      setInvite({ ...transfer, code });
      await refresh();
    } catch (failure) {
      setTransferError((failure as Error).message);
    } finally {
      setReplacing(false);
    }
  }
  const roster = drive?.roster ?? [];
  const matches = roster.filter(item => (!status || item.status === status) &&
    [item.name, item.email, item.external_id, item.department].some(field =>
      (field || "").toLowerCase().includes(query.trim().toLowerCase())));
  const titles = new Map(drive?.challenges.map(({ id, title }) => [id, title]));
  return (
    <>
      <button className="dash-back" onClick={onBack}>
        <ArrowLeft size={16} /> Placement drives
      </button>
      <ErrorBox error={error} />
      {!drive ? (
        error ? (
          <p>Drive details unavailable.</p>
        ) : (
          <DoodleLoading label="Loading drive…" />
        )
      ) : (
        <>
          <div className="dash-heading">
            <div>
              <Status value={drive.status} />
              <h1>{drive.name}</h1>
              <p>
                <Clock3 size={15} /> {drive.full_duration ? "Start window · " : ""}{date(drive.opens)} through{" "}
                {date(drive.closes)}
                {drive.full_duration && " · Each candidate gets the full challenge time."}
              </p>
            </div>
            <div className="dash-heading-actions">
              <button
                className="studio-btn quiet"
                onClick={() => onReview(id, drive.name)}
              >
                View scorecards
              </button>
              <a
                className="studio-btn accent"
                href={
                  "/api/v1/drives/" +
                  id +
                  "/invitations.xlsx?origin=" +
                  encodeURIComponent(origin)
                }
              >
                <ArrowDownToLine size={17} /> Export invitations
              </a>
            </div>
          </div>
          <div className="dash-stats">
            <div>
              <span>
                <UsersRound size={16} /> Invited
              </span>
              <strong>{drive.count}</strong>
            </div>
            <div>
              <span>
                <Clock3 size={16} /> Started
              </span>
              <strong>{drive.started}</strong>
            </div>
            <div>
              <span>
                <Check size={16} /> Completed
              </span>
              <strong>{drive.completed}</strong>
            </div>
          </div>
          {drive.status === "scheduled" && <section className="dash-card">
            <div className="dash-card-title">
              <h2>Before check-in</h2>
              <button className="studio-btn quiet" disabled={preparing} onClick={rehearse}>
                {preparing ? "Testing solutions…" : "Check event setup"}
              </button>
            </div>
            <p>Run the assigned solutions and their intentional bugs without using a candidate attempt.</p>
            <ErrorBox error={checkError} />
            {report && <div role="status">
              <p><strong>{report.cases} cases verified</strong> · {report.runner} · {report.database} · {report.seconds}s</p>
              <p>{report.model} · {report.provider ? "Access verified" : "No AI key"} · Email {report.email} · {report.seats} invited</p>
              <p>{drive.full_duration ? "Start before " : "Start by "}<strong>{date(report.latest_start)}</strong> for the full time allowance.
                A synchronized first prompt needs {report.seats} requests in one minute. Verify your Groq token limits and email allowance separately. This check sends no prompts or email.</p>
            </div>}
          </section>}
          <section className="dash-card">
            <div className="dash-card-title">
              <h2>Candidate roster</h2>
              <span>
                {matches.length} of {roster.length} · {roster.filter(r => r.status === "setup").length} in system check
              </span>
            </div>
            <div className="score-report-filters">
              <label>Find a candidate
                <input type="search" placeholder="Name, email, ID or department" value={query} onChange={e => setQuery(e.target.value)} />
              </label>
              <label>Check-in status
                <select value={status} onChange={e => setStatus(e.target.value)}>
                  <option value="">All candidates</option>
                  <option value="invited">Invited</option><option value="setup">System check</option>
                  <option value="started">In progress</option><option value="complete">Complete</option>
                  <option value="retest">Retest issued</option><option value="rejected">Rejected</option>
                  <option value="expired">Expired</option><option value="disqualified">Disqualified</option>
                </select>
              </label>
            </div>
            <div className="dash-table-wrap">
              <table className="dash-table">
                <thead>
                  <tr>
                    <th>Candidate</th>
                    <th>Assigned challenge</th>
                    <th>Check-in</th>
                    <th>Invitation</th>
                  </tr>
                </thead>
                <tbody>
                  {!matches.length && <tr><td colSpan={4}>No candidates match those filters.</td></tr>}
                  {matches.map((item) => (
                    <tr key={item.code}>
                      <td>
                        <strong>{item.name}</strong>
                        <small>
                          {item.email}
                          {item.department ? " · " + item.department : ""}
                        </small>
                      </td>
                      <td>{titles.get(item.challenge_id)}</td>
                      <td>
                        <Status value={item.status} />
                      </td>
                      <td>
                        <button
                          className="table-link"
                          onClick={() => setInvite(item)}
                        >
                          <QrCode size={16} /> View invite
                        </button>
                        {item.status === "setup" && <button className="table-link" onClick={() => {
                          setReason(""); setTransferError(""); setTransfer(item);
                        }}>Replace link</button>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          {transfer && <Modal title="Replace setup link" close={() => !replacing && setTransfer(undefined)}>
            <div className="invite-content">
              <p>Verify {transfer.name} ({transfer.email}) before continuing. The current QR code and browser access will stop working. Share the new link directly. No email will be sent.</p>
              <label>Reason for transfer
                <input value={reason} onChange={e => setReason(e.target.value)} maxLength={200} placeholder="Exam computer replaced" />
              </label>
              <ErrorBox error={transferError} />
              <button className="studio-btn accent" disabled={reason.trim().length < 5 || replacing} onClick={replaceLink}>Revoke and replace link</button>
            </div>
          </Modal>}
          {invite && origin && (
            <InviteDialog
              drive={drive}
              invite={invite}
              origin={origin}
              close={() => setInvite(undefined)}
            />
          )}
        </>
      )}
    </>
  );
}

function InviteDialog({
  drive,
  invite,
  origin,
  close,
}: {
  drive: Drive;
  invite: Invite;
  origin: string;
  close: () => void;
}) {
  const [image, setImage] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const link = origin + "/join#code=" + invite.code;

  useEffect(() => {
    const controller = new AbortController();
    let url = "";
    fetch("/api/v1/drives/" + drive.id + "/invitations/qr", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: invite.code, origin }),
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok)
          throw new Error("The QR code could not be generated.");
        const qr = await response.blob();
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(qr);
        setImage(url);
      })
      .catch((failure: Error) => {
        if (!controller.signal.aborted) setError(failure.message);
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [drive.id, invite.code, origin]);

  return (
    <Modal title={invite.name + " · invitation"} close={close}>
      <div className="invite-content">
        {image ? (
          <img
            className="invite-qr"
            src={image}
            width={168}
            height={168}
            alt="QR code for this candidate’s check-in link"
          />
        ) : (
          <div className="invite-qr qr-placeholder">
            <QrCode size={30} />
          </div>
        )}
        {drive.full_duration
          ? <p>System checks open {date(drive.opens - 900)}. Start between {date(drive.opens)} and {date(drive.closes)} for the full challenge time.</p>
          : <p>Check-in opens {date(drive.opens)}.</p>}
        <code>{invite.code}</code>
        <label>
          Check-in link{" "}
          <input
            readOnly
            value={link}
            onFocus={(event) => event.currentTarget.select()}
          />
        </label>
        <ErrorBox error={error} />
        <div className="invite-actions">
          {image && (
            <a
              className="studio-btn quiet"
              href={image}
              download="proofloop-check-in.png"
            >
              <ArrowDownToLine size={16} /> Save QR
            </a>
          )}
          <button
            className="studio-btn accent"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(link);
                setCopied(true);
              } catch {
                setError(
                  "Select the text in the check-in link field to copy it.",
                );
              }
            }}
          >
            <Copy size={16} />
            {copied ? "Copied" : "Copy link"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
