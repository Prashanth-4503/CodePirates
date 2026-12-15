"use client";

import {
  ArrowRight,
  CalendarDays,
  ChartNoAxesCombined,
  Download,
  GraduationCap,
  UsersRound,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import "./training-progress.css";
import { DoodleLoading } from "./doodle-loading";
import { ErrorBox, Modal, Pill } from "./ui";
import { format, request, type Challenge } from "./types";

type Cohort = { id: string; name: string; learners: number; rounds: number };
type Round = {
  id: string;
  name: string;
  opens: number;
  closes: number;
  status: "scheduled" | "open" | "closed";
  count: number;
  completed: number;
  retest: boolean;
  mail?: { training_scheduled?: Delivery; assessment_invite?: Delivery };
  challenges: { id: string; title: string }[];
};
type Delivery = Partial<Record<"sent" | "pending" | "failed" | "skipped", number>>;
function deliveryLabel(status?: Delivery) {
  if (!status) return "No email queued";
  return [
    status.sent && status.sent + " accepted by provider",
    status.pending && status.pending + " queued",
    status.failed && status.failed + " failed",
    status.skipped && status.skipped + " skipped",
  ].filter(Boolean).join(" · ");
}

function localDate(ms: number) {
  const instant = new Date(ms);
  return new Date(ms - instant.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

type Result = {
  round_id: string;
  status: string;
  score: number | null;
  tokens: number | null;
  debug_pass: boolean | null;
};
type Learner = {
  id: string;
  name: string;
  email: string;
  department: string;
  employee_id: string;
  results: Result[];
  change?: number | null;
};
type Metric = "score" | "debug_rate" | "tokens";
type RoundSummary = Record<Metric, number | null> & {
  name: string;
  round_id: string;
  invited: number;
  finalized: number;
};
type Comparison = {
  baseline: RoundSummary;
  latest: RoundSummary;
  matched: number;
  changed_model: number;
  warning: string | null;
  delta: Record<Metric, number> | null;
};
type Report = {
  comparison: Comparison | null;
  id: string;
  name: string;
  learners: Learner[];
  rounds: Round[];
};

const resultLabels: Record<string, string> = {
  invited: "Invited",
  setup: "System check",
  review: "Review pending",
  grading: "Grading",
  grading_error: "Grading failed",
  auto_submitted: "Submitted at deadline",
  retest: "Retest issued",
  rejected: "Rejected",
  disqualified: "Disqualified",
  absent: "Missed",
  started: "In progress",
  complete: "Submitted",
  expired: "Timed out",
};
const shortTime = (seconds: number) =>
  new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(seconds * 1000);

const metrics: [Metric, string, string, string][] = [
  ["score", "Average score", " / 100", " pts"],
  ["debug_rate", "Passed all debug tests", "%", " pp"],
  ["tokens", "Average tokens used", "", ""],
];
const signed = (value: number) => (value > 0 ? "+" : "") + format(value);

function CohortProgress({ report }: { report: Report }) {
  const comparison = report.comparison;
  if (!comparison) {
    return report.rounds.length ? (
      <p className="training-help">
        Progress appears after two rounds close. Repeat the same challenge for a direct comparison.
      </p>
    ) : null;
  }
  const { baseline, latest, matched, delta, changed_model, warning } = comparison;
  const pair = [baseline, latest];
  return (
    <section className="dash-card cohort-comparison" aria-label="Cohort progress">
      <div className="dash-card-title">
        <h2><ChartNoAxesCombined size={18} /> Cohort progress</h2>
        <Pill>{matched} of {report.learners.length} matched</Pill>
      </div>
      <div className="dash-table-wrap">
        <table className="dash-table">
          <thead>
            <tr>
              <th scope="col">Measure</th>
              <th scope="col">Baseline<small>{baseline.name}</small></th>
              <th scope="col">Latest closed round<small>{latest.name}</small></th>
              {delta && <th scope="col">Change</th>}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">Final results / invited</th>
              {pair.map((round) => <td key={round.round_id}>{round.finalized} / {round.invited}</td>)}
              {delta && <td>—</td>}
            </tr>
            {matched > 0 && metrics.map(([key, label, unit, changeUnit]) => (
              <tr key={key}>
                <th scope="row">{label}</th>
                {pair.map((round) => (
                  <td key={round.round_id}>{round[key] === null ? "—" : format(round[key]) + unit}</td>
                ))}
                {delta && <td><strong>{signed(delta[key])}{changeUnit}</strong></td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="training-help">
        {warning && <p><strong>Results shown separately.</strong> {warning}</p>}
        {!matched && <p>No learners have comparable final scores in both rounds.</p>}
        <p>
          We match learners with final results on the same AI model in both rounds.
          Retests, rejected attempts and pending reviews are excluded.
          {changed_model > 0 && ` Model changes excluded ${changed_model}.`}
        </p>
        {matched > 0 && (
          <p>
            Learners who never reached debugging count as a missed pass.
            {delta && " pp means percentage points."} Read token use alongside correctness.
          </p>
        )}
      </div>
    </section>
  );
}

export function TrainingCohorts({
  administrator,
  onReview,
  emailMode,
}: {
  administrator: boolean;
  onReview: (id: string, title: string) => void;
  emailMode?: "live" | "test" | "disabled";
}) {
  const [cohorts, setCohorts] = useState<Cohort[]>();
  const [selected, setSelected] = useState("");
  const [report, setReport] = useState<Report>();
  const [challenges, setChallenges] = useState<Challenge[]>([]);
  const [learner, setLearner] = useState<Learner>();
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [dialog, setDialog] = useState<"import" | "append" | "round">();
  const [formError, setFormError] = useState("");
  const [notice, setNotice] = useState("");
  const [reload, setReload] = useState(0);
  const [opening, setOpening] = useState("");
  const [closing, setClosing] = useState("");
  const [task, setTask] = useState("");
  const [query, setQuery] = useState("");
  const [title, setTitle] = useState("");
  const [pending, setPending] = useState<"cohort" | "round">();
  const cohortId = selected || cohorts?.[0]?.id;
  const detail = report?.id === cohortId ? report : undefined;
  const normalize = (name: string) => name.trim().replace(/\s+/g, " ").toLowerCase();
  const existing = cohorts?.filter(item => normalize(item.name) === normalize(title)) ?? [];
  const duration = challenges.find(item => item.id === task)?.minutes ?? 1;
  const start = Date.parse(opening);
  const end = Date.parse(closing);
  const week = 7 * 86400000;
  const validStart = Number.isFinite(start);
  const learners = detail?.learners.filter(person =>
    [person.name, person.email, person.department, person.employee_id]
      .some(value => value.toLowerCase().includes(query.trim().toLowerCase())),
  ) ?? [];

  function show(next: typeof dialog) {
    if (pending) return;
    setDialog(next);
    setTitle(next === "append" ? detail?.name || "" : "");
    setFormError("");
    setOpening("");
    setClosing("");
    setTask("");
  }

  function validateDates() {
    if (!validStart || !Number.isFinite(end)) return "Enter both dates and times.";
    if (localDate(start) !== opening || localDate(end) !== closing)
      return "Choose valid local times. Check for a daylight saving change.";
    if (start <= Date.now()) return "Choose a future opening time.";
    if (start > Date.now() + 365 * 86400000) return "Open the round within the next 365 days.";
    if (end <= start) return "The closing time must be after the opening time.";
    if (end - start < duration * 60000) return "Allow at least " + duration + " minutes for this challenge.";
    if (end - start > week) return "A round can stay open for up to seven days.";
    return "";
  }

  useEffect(() => {
    const controller = new AbortController();
    request<Cohort[]>("/training", { signal: controller.signal })
      .then(setCohorts)
      .catch((failure: Error) => {
        if (!controller.signal.aborted) setError(failure.message);
      });
    if (administrator) {
      request<Challenge[]>("/admin/challenges", { signal: controller.signal })
        .then((all) =>
          setChallenges(all.filter((challenge) => challenge.published)),
        )
        .catch((failure: Error) => {
          if (!controller.signal.aborted) setError(failure.message);
        });
    }
    return () => controller.abort();
  }, [administrator]);

  useEffect(() => {
    if (!cohortId) return;
    const controller = new AbortController();
    setDetailError("");
    request<Report>("/training/" + cohortId, { signal: controller.signal })
      .then(next => { if (!controller.signal.aborted) setReport(next); })
      .catch((failure: Error) => {
        if (!controller.signal.aborted) setDetailError(failure.message);
      });
    return () => controller.abort();
  }, [cohortId, reload]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    if (pending) return;
    if (dialog === "append" && cohortId) fields.set("target", cohortId);
    setPending("cohort");
    setFormError("");
    try {
      const cohort = await request<Cohort & { added: number; skipped: number; merged: boolean }>("/training", {
        method: "POST",
        data: fields,
      });
      setCohorts(current => [cohort, ...(current || []).filter(item => item.id !== cohort.id)]);
      setNotice((cohort.merged ? "Roster updated. " : "Cohort created. ") +
        cohort.added + " added · " + cohort.skipped + " already enrolled.");
      setQuery("");
      setReport(undefined);
      setReload(n => n + 1);
      setDetailError("");
      setSelected(cohort.id);
      setDialog(undefined);
    } catch (failure) {
      setFormError((failure as Error).message);
    } finally {
      setPending(undefined);
    }
  }

  async function schedule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    if (pending || !cohortId) return;
    const problem = validateDates();
    if (problem) return setFormError(problem);
    setPending("round");
    setFormError("");
    try {
      const saved = await request<Round & { queued: number; notices: number; advance: boolean }>("/training/" + cohortId + "/rounds", {
        method: "POST",
        data: {
          name: fields.get("name"),
          challenge_id: fields.get("challenge"),
          opens: new Date(start).toISOString(),
          closes: new Date(end).toISOString(),
        },
      });
      setDialog(undefined);
      setNotice("Round scheduled. " + (saved.queued
        ? (saved.advance ? saved.notices + " notices queued now. " + saved.queued + " check-in emails scheduled for " + shortTime(saved.opens - 900) + "."
          : saved.queued + " check-in emails queued now.")
        : "No email queued.") + (saved.queued < saved.count ? " Download check-in links for learners without email." : ""));
      setCohorts((current) =>
        current?.map((item) =>
          item.id === cohortId ? { ...item, rounds: item.rounds + 1 } : item,
        ),
      );
      setReload(n => n + 1);
    } catch (failure) {
      setFormError((failure as Error).message);
    } finally {
      setPending(undefined);
    }
  }

  return (
    <div className="cohort-page">
      <div className="dash-heading">
        <div>
          <h1>Training cohorts</h1>
          <p>Manage learners, schedule rounds and compare results over time.</p>
        </div>
        {administrator && <button className="studio-btn accent" disabled={!cohorts}
          onClick={() => show("import")}><UsersRound size={17}/> Create cohort</button>}
      </div>
      <ErrorBox error={error || detailError} />
      {detailError && <button className="table-link" onClick={() => setReload(n => n+1)}>Retry loading progress</button>}
      {notice && <p role="status" className="cohort-notice">{notice}</p>}
      {!cohorts && !error && <DoodleLoading label="Loading cohorts…" />}
      {cohorts?.length === 0 && <section className="dash-card dash-empty">
        <GraduationCap size={30} />
        <h2>No training cohorts yet</h2>
        <p>{administrator ? "Create your first cohort with an Excel roster." : "Cohorts appear here once your administrator imports learners."}</p>
      </section>}
      {!!cohorts?.length && (
        <section className="dash-card cohort-bar">
          <label>Selected cohort
            <select value={cohortId} disabled={!!pending} onChange={e => {
              setNotice(""); setDetailError(""); setQuery(""); setSelected(e.target.value);
            }}>
              {cohorts.map(item => <option value={item.id} key={item.id}>
                {item.name} · {item.learners} learners · {item.rounds} rounds
                {cohorts.some(other => other.id !== item.id && normalize(other.name) === normalize(item.name)) ? " · " + item.id.slice(0,6) : ""}
              </option>)}
            </select>
          </label>
          {detail && <div className="cohort-actions">
            {administrator && <button className="studio-btn quiet" onClick={() => show("append")}>
              <UsersRound size={16} /> Add learners
            </button>}
            <a className="studio-btn quiet" href={"/api/v1/training/" + detail.id + "/progress.xlsx"}>
              <Download size={16} /> Export progress
            </a>
          </div>}
        </section>
      )}
      {administrator && (dialog === "import" || dialog === "append") && (
        <Modal title={dialog === "append" ? "Add learners" : "Create a cohort"} close={() => show(undefined)}>
          <form className="cohort-form" onSubmit={create}>
            <label>Cohort name
              <input name="name" value={title} onChange={e => setTitle(e.target.value)}
                readOnly={dialog === "append"} required maxLength={100} placeholder="Engineering onboarding" />
            </label>
            <p>{dialog === "append" || existing.length
              ? "New learners will join this cohort for future rounds. Existing learners and scheduled rounds stay unchanged."
              : "Using an existing cohort name adds new learners to that roster."}</p>
            <label>Learner roster (.xlsx)
              <input type="file" name="file" accept=".xlsx" required />
            </label>
            <p>Include Name and Email in the first row. Department and Employee ID are optional.</p>
            <a className="table-link" href="/api/v1/training/template.xlsx">
              <Download size={15} /> Download Excel template
            </a>
            <ErrorBox error={formError}/>
            <button className="studio-btn accent" disabled={!!pending || !title.trim()}>
              {pending ? "Importing…" : dialog === "append" || existing.length ? "Add learners" : "Create cohort"}
            </button>
          </form>
        </Modal>
      )}
      {administrator && dialog === "round" && detail && (
        <Modal title="Schedule a round" close={() => show(undefined)}>
          <form className="cohort-form" onSubmit={schedule} onChange={() => setFormError("")}>
            <p><strong>{detail.name}</strong> · {detail.learners.length} learners</p>
            <label>Round name
              <input name="name" required maxLength={100} placeholder="Baseline assessment" />
            </label>
            <label>Challenge
              <select name="challenge" required value={task} onChange={e => setTask(e.target.value)}>
                <option value="" disabled>Choose a published challenge</option>
                {challenges.map(challenge => (
                  <option value={challenge.id} key={challenge.id}>{challenge.title} · {challenge.minutes} min</option>
                ))}
              </select>
            </label>
            <div className="training-time-fields">
              <label>Opens
                <input type="datetime-local" name="opens" required value={opening}
                  min={localDate(Date.now()+60000)} max={localDate(Date.now()+365*86400000)}
                  onChange={e => setOpening(e.target.value)} />
              </label>
              <label>Closes
                <input type="datetime-local" name="closes" required value={closing}
                  min={validStart ? localDate(start + duration*60000) : undefined}
                  max={validStart ? localDate(start + week) : undefined}
                  onChange={e => setClosing(e.target.value)} />
              </label>
            </div>
            <p>Times in {Intl.DateTimeFormat().resolvedOptions().timeZone}. {task && "Allow at least " + duration + " minutes. "}Maximum window of 7 days.</p>
            {opening && closing && validateDates() && <p role="alert">{validateDates()}</p>}
            <p>{emailMode === "live"
              ? validStart && start - Date.now() <= 900000
                ? "We’ll queue one check-in email per learner now."
                : "We’ll email learners when you schedule, then send check-in links and QR codes 15 minutes before opening."
              : "Email is limited or disabled. Download the private check-in links after scheduling."}</p>
            <ErrorBox error={formError}/>
            <button className="studio-btn accent" disabled={!!pending || !challenges.length || !!(opening && closing && validateDates())}>
              {pending ? "Scheduling…" : "Schedule round"}
            </button>
          </form>
        </Modal>
      )}
      {cohortId && !detail && !detailError && (
        <DoodleLoading label="Loading cohort progress…" />
      )}
      {detail && (
        <div className="training-detail">
          <section className="dash-card cohort-rounds">
            <div className="dash-card-title">
              <h2><CalendarDays size={17} /> Assessment rounds</h2>
              <div className="cohort-actions">
                <button className="table-link" onClick={() => setReload(n => n+1)}>Refresh</button>
                {administrator && <button className="studio-btn accent" onClick={() => show("round")} disabled={!challenges.length}>
                  Schedule a round
                </button>}
              </div>
            </div>
            {administrator && !challenges.length && <p className="training-help">Publish a challenge to schedule a round.</p>}
              {detail.rounds.length === 0 && (
                <p className="ops-muted training-empty">
                  Schedule a baseline round to get started.
                </p>
              )}
              <ul className="training-round-list">
                {[...detail.rounds].reverse().map((round) => (
                  <li key={round.id}>
                    <div>
                      <strong>{round.name}</strong>{" "}
                      <Pill>
                        {round.status === "open"
                          ? "Open"
                          : round.status === "scheduled"
                            ? "Scheduled"
                            : "Closed"}
                      </Pill>
                    </div>
                    <p>
                      {round.challenges[0]?.title} · {round.completed}/
                      {round.count} submitted
                    </p>
                    <p>
                      {shortTime(round.opens)} to {shortTime(round.closes)}
                    </p>
                    {administrator && <div className="round-mail">
                      {round.mail?.training_scheduled && <p>Schedule notice · {deliveryLabel(round.mail.training_scheduled)}</p>}
                      <p>Check-in email · {deliveryLabel(round.mail?.assessment_invite)}</p>
                    </div>}
                    <div className="training-links">
                      <button
                        className="table-link"
                        type="button"
                        onClick={() => onReview(round.id, round.name)}
                      >
                        Scorecards <ArrowRight size={14} />
                      </button>
                      {administrator && (
                        <a
                          href={
                            "/api/v1/drives/" + round.id + "/invitations.xlsx"
                          }
                          className="table-link"
                        >
                          <Download size={14} /> Check-in links
                        </a>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          <CohortProgress report={detail} />
          <section className="dash-card cohort-roster">
            <div className="dash-card-title">
              <h2>Learner progress ({learners.length})</h2>
              <input type="search" aria-label="Search learners" placeholder="Name, email, ID or department"
                value={query} onChange={e => setQuery(e.target.value)} />
            </div>
            {!learners.length && <p className="training-help">No matching learners.</p>}
            <div className="dash-table-wrap">
              <table className="dash-table">
                <thead>
                  <tr>
                    <th>Learner</th>
                    <th>Final results</th>
                    <th>Latest final score</th>
                    {detail.comparison?.delta && <th>Baseline to latest closed</th>}
                    <th aria-label="History" />
                  </tr>
                </thead>
                <tbody>
                  {learners.map((person) => {
                    const final = person.results.filter((result) => result.score !== null);
                    const latest = final.at(-1)?.score;
                    return (
                      <tr key={person.id}>
                        <td>
                          <strong>{person.name}</strong>
                          <small>
                            {[
                              person.department,
                              person.employee_id,
                              person.email,
                            ]
                              .filter(Boolean)
                              .join(" · ")}
                          </small>
                        </td>
                        <td>
                          {final.length}
                        </td>
                        <td>
                          {latest == null
                            ? "—"
                            : format(latest) + " / 100"}
                        </td>
                        {detail.comparison?.delta && (
                          <td>{person.change == null ? "—" : signed(person.change)}</td>
                        )}
                        <td>
                          <button
                            className="table-link"
                            type="button"
                            onClick={() => setLearner(person)}
                          >
                            History <ArrowRight size={14} />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="training-help">
              History includes every round and retest. Only matched learners have a baseline change.
            </p>
          </section>
        </div>
      )}
      {learner && detail && (
        <Modal
          title={learner.name + " · Round history"}
          close={() => setLearner(undefined)}
        >
          <div className="dash-table-wrap">
            <table className="dash-table">
              <thead>
                <tr>
                  <th>Round</th>
                  <th>Status</th>
                  <th>Score</th>
                  <th>Full debug pass</th>
                  <th>Tokens</th>
                </tr>
              </thead>
              <tbody>
                {learner.results.map((result) => (
                  <tr key={result.round_id}>
                    <td>
                      {
                        detail.rounds.find(
                          (round) => round.id === result.round_id,
                        )?.name
                      }
                    </td>
                    <td>{resultLabels[result.status] || result.status}</td>
                    <td>
                      {result.score === null ? "—" : format(result.score)}
                    </td>
                    <td>{result.debug_pass === null ? "—" : result.debug_pass ? "Yes" : "No"}</td>
                    <td>
                      {result.tokens === null ? "—" : format(result.tokens)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!learner.results.length && <p>This learner has no assigned rounds.</p>}
        </Modal>
      )}
    </div>
  );
}
