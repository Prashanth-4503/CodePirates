"use client";

import { ChallengeSketch, challengeGoal } from "./challenge-sketch";
import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, BookOpen, Clock3, CodeXml, Flag, Zap } from "lucide-react";
import { useEffect, useState } from "react";
import {
  format,
  languageName,
  request,
  stageName,
  type Challenge,
  type Session,
} from "./types";
import { ErrorBox, Modal, Pill } from "./ui";
import { DoodleLoading } from "./doodle-loading";
import "./practice-history.css";
import { attemptPath } from "../lib/workspace-routes";

type Attempt = Pick<
  Session,
  "id" | "practice" | "model" | "used" | "challenge" | "stage" | "deadline" | "started" | "score" | "finalizing" | "evaluation_error" | "completion_reason" | "review_required" | "decision"
> & { training_round?: string };
type TrainingRound = {
  code: string;
  cohort: string;
  organization: string;
  name: string;
  opens: number;
  closes: number;
  window: "scheduled" | "open" | "closed";
  session_id: string | null;
  status: string;
};
type CandidateData = {
  challenges: Challenge[];
  attempts: Attempt[];
  training?: TrainingRound[];
};
type Opened = { access: string; session: Session };

function practiceChanges(attempts: Attempt[]) {
  const previous = new Map<string, Attempt>();
  const changes = new Map<string, number>();
  // Only compare confirmed attempts on the same version and scoring rubric.
  for (const attempt of [...attempts].sort((a, b) => a.started - b.started)) {
    if (!attempt.practice || attempt.training_round || attempt.review_required || attempt.finalizing ||
      attempt.evaluation_error || (attempt.decision && attempt.decision.action !== "clear") ||
      (attempt.stage !== "complete" && attempt.completion_reason !== "time_limit")) continue;
    const key = JSON.stringify([attempt.challenge.id, attempt.challenge.version, attempt.score.version, attempt.model]);
    const last = previous.get(key);
    if (last) changes.set(attempt.id, Math.round((attempt.score.total - last.score.total) * 100) / 100);
    previous.set(key, attempt);
  }
  return changes;
}

export function CandidateHome() {
  const router = useRouter();
  const [data, setData] = useState<CandidateData>();
  const [selected, setSelected] = useState<Challenge>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let visible = true;
    request<CandidateData>("/candidate")
      .then((result) => {
        if (!visible) return;
        setData(result);
        const retry = new URLSearchParams(location.hash.slice(1)).get("retry");
        if (retry) {
          history.replaceState(history.state, "", location.pathname + location.search);
          const challenge = result.challenges.find(item => item.id === retry);
          if (challenge) setSelected(challenge);
          else setError("That practice challenge is no longer available. Choose another below.");
        }
      })
      .catch((failure: Error) => {
        if (visible) setError(failure.message);
      });
    return () => {
      visible = false;
    };
  }, []);

  const changes = practiceChanges(data?.attempts ?? []);

  async function open(path: string, method: "GET" | "POST") {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await request<Opened>(path, { method });
      sessionStorage.setItem(
        "proofloop-account-session",
        JSON.stringify({ id: result.session.id, access: result.access }),
      );
      router.push(attemptPath("account", result.session.id));
    } catch (failure) {
      setError((failure as Error).message);
      setBusy(false);
    }
  }

  return (
    <>
      <header className="studio-workbench-intro">
        <div>
          <h1>My assessments</h1>
          <p>Open an assigned assessment or choose a challenge for independent practice.</p>
        </div>
        <Image
          className="workbench-illustration"
          src="/doodles/workbench.webp"
          width={470}
          height={300}
          alt=""
          unoptimized
        />
      </header>
      <nav className="candidate-practice-links" aria-label="Candidate practice">
        <Link className="studio-btn quiet" href="/labs" prefetch={false}>
          <BookOpen size={17} /> PromptProof Labs <ArrowRight size={15} />
        </Link>
        <Link className="studio-btn quiet" href="/games" prefetch={false}>
          <Flag size={17} /> Prompt Circuit <ArrowRight size={15} />
        </Link>
      </nav>
      {!selected && <ErrorBox error={error} />}
      {!selected && busy && <DoodleLoading label="Opening your assessment…" />}
      {!!data?.training?.length && (
        <section
          className="dash-card candidate-history"
          aria-labelledby="training-heading"
        >
          <div className="dash-card-title">
            <h2 id="training-heading">My training rounds</h2>
          </div>
          <ul className="training-round-list">
            {data.training.map((round) => (
              <li key={round.code}>
                <strong>{round.name}</strong>
                <p>
                  {round.organization} · {round.cohort} ·{" "}
                  {round.status === "complete"
                    ? "Submitted"
                    : round.window === "closed"
                      ? "Closed"
                      : round.window === "open"
                        ? "Open now"
                        : "Opens " +
                          new Date(round.opens * 1000).toLocaleString()}
                </p>
                <div className="training-links">
                  {round.session_id ? (
                    <button
                      className="table-link"
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void open(
                          "/candidate/attempts/" + round.session_id,
                          "GET",
                        )
                      }
                    >
                      Open attempt <ArrowRight size={14} />
                    </button>
                  ) : (
                    round.window !== "closed" && (
                      <Link
                        className="table-link"
                        href={"/join#code=" + encodeURIComponent(round.code)}
                      >
                        Check in <ArrowRight size={14} />
                      </Link>
                    )
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="dash-card" aria-labelledby="available-heading">
        <div className="dash-card-title">
          <h2 id="available-heading">Independent practice</h2>
        </div>
        <p className="practice-detail">Practice without a camera, microphone or full screen. Assigned assessments have separate checks.</p>
        {!data ? (
          <div className="dash-empty">
            {error ? (
              <p>Challenges unavailable.</p>
            ) : (
              <DoodleLoading label="Loading challenges…" />
            )}
          </div>
        ) : data.challenges.length ? (
          <div className="candidate-challenges">
            {data.challenges.map((challenge) => {
              const active = data.attempts.find(
                (attempt) =>
                  attempt.practice && !attempt.training_round &&
                  attempt.challenge.id === challenge.id &&
                  (attempt.stage === "build" || attempt.stage === "debug"),
              );
              return (
                <article className="candidate-challenge" key={challenge.id}>
                  <ChallengeSketch id={challenge.id} />
                  <div>
                    <h3>{challenge.title}</h3>
                    <p>{challengeGoal(challenge)}</p>
                    <div className="candidate-challenge-meta">
                      <span>
                        <CodeXml size={15} />
                        {languageName(challenge.language)}
                      </span>
                      <span>
                        <Clock3 size={15} />
                        {challenge.minutes} min
                      </span>
                      <span>
                        <Zap size={15} />
                        {format(challenge.budget)} tokens
                      </span>
                    </div>
                  </div>
                  <button
                    className="studio-btn accent"
                    disabled={busy}
                    onClick={() =>
                      active
                        ? void open("/candidate/attempts/" + active.id, "GET")
                        : setSelected(challenge)
                    }
                  >
                    {active ? "Resume" : "View challenge"} <ArrowRight size={16} />
                  </button>
                </article>
              );
            })}
          </div>
        ) : (
          <div className="dash-empty">
            <p>No challenges are available yet.</p>
          </div>
        )}
      </section>
      {data && data.attempts.length > 0 && (
        <section className="dash-card candidate-history">
          <div className="dash-card-title">
            <h2>My attempts</h2>
          </div>
          {changes.size > 0 && <p className="practice-detail">Score changes compare practice attempts using the same model, challenge version and scoring rubric.</p>}
          <div className="dash-table-wrap">
            <table className="dash-table">
              <thead>
                <tr>
                  <th>Challenge</th>
                  <th>Status</th>
                  <th>Score</th>
                  <th>Tokens used</th>
                  <th aria-label="Open attempt" />
                </tr>
              </thead>
              <tbody>
                {data.attempts.map((attempt) => (
                  <tr key={attempt.id}>
                    <td>
                      <strong>
                        {attempt.training_round || attempt.challenge.title}
                      </strong>
                      <small>
                        {attempt.practice ? "Practice · " : ""}{new Date(attempt.started * 1000).toLocaleString(undefined,
                          { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" })}
                      </small>
                    </td>
                    <td>
                      <Pill>{attempt.decision?.action === "reject" ? "Rejected" : attempt.decision?.action === "retest" ? "Retest issued" : attempt.finalizing ? "Grading" : attempt.evaluation_error ? "Needs review" : stageName(attempt.stage)}</Pill>
                    </td>
                    <td>
                      {(!attempt.decision || attempt.decision.action === "clear") && !attempt.finalizing && !attempt.evaluation_error &&
                      (attempt.stage === "complete" || attempt.completion_reason === "time_limit")
                        ? format(attempt.score.total) + " / 100" + (attempt.review_required ? " · Provisional" : "")
                        : "—"}
                      {changes.has(attempt.id) && (
                        <small className="practice-change">
                          {changes.get(attempt.id)! > 0 && "+"}
                          {changes.get(attempt.id) === 0 ? "No change" : format(changes.get(attempt.id)!) + " pts"}
                        </small>
                      )}
                    </td>
                    <td>{format(attempt.used)} / {format(attempt.challenge.budget)}</td>
                    <td>
                      <button
                        className="table-link"
                        disabled={busy}
                        onClick={() =>
                          void open("/candidate/attempts/" + attempt.id, "GET")
                        }
                      >
                        Open <ArrowRight size={15} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {selected && (
        <Modal
          title={selected.title}
          close={() => {
            if (!busy) {
              setSelected(undefined);
              setError("");
            }
          }}
        >
          <p>{selected.description}</p>
          <p>
            Your {selected.minutes}-minute timer starts when you select Start practice. No camera or microphone needed.
          </p>
          <ErrorBox error={error} />
          {busy && <DoodleLoading label="Getting your assessment ready…" />}
          <div className="modal-actions">
            <button
              type="button"
              className="studio-btn quiet"
              disabled={busy}
              onClick={() => {
                setSelected(undefined);
                setError("");
              }}
            >
              Cancel
            </button>
            <button
              type="button"
              className="studio-btn accent"
              disabled={busy}
              onClick={() =>
                void open(
                  "/candidate/challenges/" + encodeURIComponent(selected.id),
                  "POST",
                )
              }
            >
              {busy ? "Opening…" : "Start practice"} <ArrowRight size={16} />
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
