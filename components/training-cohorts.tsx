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
  challenges: { id: string; title: string }[];
};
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
  const [pending, setPending] = useState<"cohort" | "round">();
  const cohortId = selected || cohorts?.[0]?.id;
  const detail = report?.id === cohortId ? report : undefined;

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
    request<Report>("/training/" + cohortId, { signal: controller.signal })
      .then(setReport)
      .catch((failure: Error) => {
        if (!controller.signal.aborted) setDetailError(failure.message);
      });
    return () => controller.abort();
  }, [cohortId]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    setPending("cohort");
    setError("");
    try {
      const cohort = await request<Cohort>("/training", {
        method: "POST",
        data: fields,
      });
      setCohorts((current) => [cohort, ...(current ?? [])]);
      setDetailError("");
      setSelected(cohort.id);
      form.reset();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setPending(undefined);
    }
  }

  async function schedule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    setPending("round");
    setError("");
    try {
      await request<Round>("/training/" + cohortId + "/rounds", {
        method: "POST",
        data: {
          name: fields.get("name"),
          challenge_id: fields.get("challenge"),
          opens: new Date(String(fields.get("opens"))).toISOString(),
          closes: new Date(String(fields.get("closes"))).toISOString(),
        },
      });
      form.reset();
      setCohorts((current) =>
        current?.map((item) =>
          item.id === cohortId ? { ...item, rounds: item.rounds + 1 } : item,
        ),
      );
      setReport(await request<Report>("/training/" + cohortId));
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setPending(undefined);
    }
  }

  return (
    <>
      <div className="dash-heading">
        <div>
          <h1>Training cohorts</h1>
          <p>
            Enroll a group once, schedule practice rounds, and track progress
            over time. Each cohort belongs to your organization. Invited learners
            use their own accounts to access their assigned rounds.
          </p>
        </div>
      </div>
      <ErrorBox error={error || detailError} />
      <div className="team-grid training-overview">
        <section className="dash-card">
          <div className="dash-card-title">
            <h2>
              <GraduationCap size={18} /> Your cohorts
            </h2>
          </div>
          {!cohorts && !error && <DoodleLoading label="Loading cohorts…" />}
          {cohorts?.length === 0 && (
            <p className="ops-muted training-empty">No training cohorts yet.</p>
          )}
          <ul className="training-cohort-list">
            {cohorts?.map((cohort) => (
              <li key={cohort.id}>
                <button
                  type="button"
                  aria-pressed={cohort.id === cohortId}
                  disabled={!!pending}
                  onClick={() => {
                    setDetailError("");
                    setSelected(cohort.id);
                  }}
                >
                  <span>
                    <strong>{cohort.name}</strong>
                    <small>
                      {cohort.learners} learners · {cohort.rounds} rounds
                    </small>
                  </span>
                  <ArrowRight size={16} />
                </button>
              </li>
            ))}
          </ul>
        </section>
        {administrator && (
          <section className="dash-card">
            <div className="dash-card-title">
              <h2>
                <UsersRound size={17} /> Create a cohort
              </h2>
            </div>
            <form className="drive-form-fields" onSubmit={create}>
              <label>
                Cohort name
                <input
                  name="name"
                  required
                  maxLength={100}
                  placeholder="Engineering onboarding"
                />
              </label>
              <label>
                Learner roster
                <input type="file" name="file" accept=".xlsx" required />
              </label>
              <a className="table-link" href="/api/v1/training/template.xlsx">
                <Download size={15} /> Download Excel template
              </a>
              <button className="studio-btn accent" disabled={!!pending}>
                {pending === "cohort" ? "Importing…" : "Create cohort"}
              </button>
            </form>
          </section>
        )}
      </div>
      {cohortId && !detail && !detailError && (
        <DoodleLoading label="Loading cohort progress…" />
      )}
      {detail && (
        <div className="training-detail">
          <div className="dash-heading">
            <div>
              <h2>{detail.name}</h2>
              <p>{detail.learners.length} learners</p>
            </div>
            <a
              className="studio-btn quiet"
              href={"/api/v1/training/" + detail.id + "/progress.xlsx"}
            >
              <Download size={16} /> Export progress
            </a>
          </div>
          <CohortProgress report={detail} />
          <div className="team-grid">
            <section className="dash-card">
              <div className="dash-card-title">
                <h2>
                  <CalendarDays size={17} /> Assessment rounds
                </h2>
              </div>
              {detail.rounds.length === 0 && (
                <p className="ops-muted training-empty">
                  Schedule a baseline round to get started.
                </p>
              )}
              <ul className="training-round-list">
                {detail.rounds.map((round) => (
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
            {administrator && (
              <section className="dash-card">
                <div className="dash-card-title">
                  <h2>Schedule a round</h2>
                </div>
                <form
                  className="drive-form-fields"
                  onSubmit={schedule}
                  key={detail.id}
                >
                  <label>
                    Round name
                    <input
                      name="name"
                      required
                      maxLength={100}
                      placeholder="Baseline assessment"
                    />
                  </label>
                  <label>
                    Challenge
                    <select name="challenge" required defaultValue="">
                      <option value="" disabled>
                        Choose a published challenge
                      </option>
                      {challenges.map((challenge) => (
                        <option value={challenge.id} key={challenge.id}>
                          {challenge.title}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="training-time-fields">
                    <label>
                      Opens
                      <input type="datetime-local" name="opens" required />
                    </label>
                    <label>
                      Closes
                      <input type="datetime-local" name="closes" required />
                    </label>
                  </div>
                  <p>
                    {emailMode === "live"
                      ? "Check-in invitations are queued for 15 minutes before opening."
                      : "Download the private check-in links to share with your learners."}
                  </p>
                  <button
                    className="studio-btn accent"
                    disabled={!!pending || !challenges.length}
                  >
                    {pending === "round" ? "Scheduling…" : "Schedule round"}
                  </button>
                </form>
              </section>
            )}
          </div>
          <section className="dash-card">
            <div className="dash-card-title">
              <h2>Learner progress</h2>
            </div>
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
                  {detail.learners.map((person) => {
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
          {!learner.results.length && <p>No rounds have been scheduled.</p>}
        </Modal>
      )}
    </>
  );
}
