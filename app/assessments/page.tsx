"use client";

import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  ArrowUpRight,
  Clock3,
  CodeXml,
  Flag,
  ListChecks,
  Zap,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { ChallengeSketch, challengeGoal } from "../../components/challenge-sketch";
import { Logo } from "../../components/identity";
import { DoodleLoading } from "../../components/doodle-loading";
import { attemptPath } from "../../lib/workspace-routes";
import {
  type Challenge,
  type Session,
  format,
  languageName,
  requestWhenReady,
} from "../../components/types";

export default function AssessmentLibrary() {
  const router = useRouter();
  const [challenges, setChallenges] = useState<Challenge[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");

  useEffect(() => {
    let mounted = true;
    requestWhenReady<Challenge[]>("/challenges")
      .then((items) => {
        if (!mounted) return;
        const available = items.filter((item) => item.published);
        const linked = new URLSearchParams(location.search).get("challenge");
        setChallenges(available);
        if (linked && available.some((item) => item.id === linked)) {
          setSelected(linked);
        } else if (linked) {
          setLoadError(
            "This challenge is unavailable. Choose one from the library.",
          );
        }
      })
      .catch((error: Error) => {
        if (mounted) setLoadError(error.message);
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, [refresh]);

  async function start(
    event: FormEvent<HTMLFormElement>,
    challenge: Challenge,
  ) {
    event.preventDefault();
    if (starting || !name.trim()) return;
    setStarting(true);
    setStartError("");
    try {
      const { session, access } = await requestWhenReady<{
        session: Session;
        access: string;
      }>("/challenges/" + challenge.id + "/join", {
        method: "POST",
        data: { candidate: name.trim() },
      });
      sessionStorage.setItem(
        "proofloop-session",
        JSON.stringify({ id: session.id, access }),
      );
      router.push(attemptPath("attempt", session.id));
    } catch (error) {
      setStartError((error as Error).message);
      setStarting(false);
    }
  }

  return (
    <div className="public-site assessment-library">
      <header className="studio-header studio-width">
        <Logo />
        <nav aria-label="Library navigation">
          <Link href="/workspace?view=candidate">Candidate workspace</Link>
          <Link href="/join">Candidate check-in</Link>
        </nav>
        <div className="studio-header-actions">
          <Link className="studio-btn dark" href="/sign-in">
            Sign in <ArrowUpRight size={15} />
          </Link>
        </div>
      </header>
      <main className="studio-width">
        <section className="library-intro" aria-labelledby="library-title">
          <div>
            <span className="library-kicker">Independent practice</span>
            <h1 id="library-title">Assessment library</h1>
            <p>
              Guide AI, test the code and repair a bug. No camera, microphone
              or full screen required.
            </p>
          </div>
          <Image
            src="/doodles/workbench.webp"
            width={200}
            height={128}
            alt=""
            loading="eager"
            unoptimized
          />
        </section>
        <section className="library-list" aria-labelledby="library-challenges">
          <header>
            <h2 id="library-challenges">Practice challenges</h2>
            <Link href="/join">
              Enter invite code <ArrowUpRight size={14} />
            </Link>
          </header>
          {loading && <DoodleLoading label="Loading challenges…" centered />}
          {loadError && (
            <p className="library-message" role="alert">
              {loadError}{" "}
              <button
                type="button"
                onClick={() => {
                  setLoadError("");
                  setLoading(true);
                  setRefresh((value) => value + 1);
                }}
              >
                Retry
              </button>
            </p>
          )}
          {!loading && !loadError && !challenges.length && (
            <p className="library-message">
              No practice challenges are available.
            </p>
          )}
          {challenges.map((challenge) => (
            <article className="library-challenge" key={challenge.id}>
              <div className="library-challenge-main">
                <ChallengeSketch id={challenge.id} />
                <div>
                  <h3 id={`title-${challenge.id}`}>{challenge.title}</h3>
                  <p>{selected === challenge.id ? challenge.description : challengeGoal(challenge)}</p>
                  <div className="library-facts">
                    <span><CodeXml size={15} /> {languageName(challenge.language)}</span>
                    <span>
                      <Clock3 size={14} /> {challenge.minutes} min
                    </span>
                    <span>
                      <Zap size={14} /> {format(challenge.budget)} tokens
                    </span>
                    <span>
                      <ListChecks size={14} /> Build and debug
                    </span>
                  </div>
                </div>
                {selected !== challenge.id && (
                  <button
                    type="button"
                    className="studio-btn accent"
                    aria-describedby={`title-${challenge.id}`}
                    disabled={starting}
                    onClick={() => {
                      setSelected(challenge.id);
                      setStartError("");
                    }}
                  >
                    View challenge <ArrowRight size={16} />
                  </button>
                )}
              </div>
              {selected === challenge.id && (
                <form
                  className="library-start"
                  onSubmit={(event) => void start(event, challenge)}
                >
                  <label htmlFor="library-name">Your name</label>
                  <div>
                    <input
                      id="library-name"
                      autoComplete="name"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                      required
                      maxLength={80}
                      autoFocus
                    />
                    <button
                      className="studio-btn dark"
                      disabled={starting || !name.trim()}
                      type="submit"
                    >
                      {starting ? (
                        <DoodleLoading label="Opening assessment…" />
                      ) : (
                        <>
                          Start practice <ArrowRight size={16} />
                        </>
                      )}
                    </button>
                    <button
                      className="library-cancel"
                      disabled={starting}
                      onClick={() => setSelected("")}
                      type="button"
                    >
                      Cancel
                    </button>
                  </div>
                  <small>Your {challenge.minutes}-minute timer starts when you select Start practice. Keep this tab to return to your guest attempt.</small>
                  {startError && <p role="alert">{startError}</p>}
                </form>
              )}
            </article>
          ))}
        </section>
        <aside className="library-race">
          <span>
            <Flag size={20} />
          </span>
          <div>
            <strong>Prompt Circuit</strong>
            <p>Race friends in a live multiplayer prompt challenge.</p>
          </div>
          <Link href="/workspace?view=candidate">
            Open candidate workspace <ArrowUpRight size={16} />
          </Link>
        </aside>
      </main>
    </div>
  );
}
