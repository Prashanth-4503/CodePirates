"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import {
  BarChart3,
  CircleHelp,
  Code2,
  LayoutGrid,
  Menu,
  Settings2,
  Timer,
  X,
  Zap,
} from "lucide-react";
import {
  attemptPath,
  isAttemptId,
  signInPath,
} from "../../lib/workspace-routes";
import { Logo } from "../../components/identity";
import { DoodleLoading } from "../../components/doodle-loading";
import {
  ChallengeCard,
  ErrorBox,
  Home,
  Modal,
  Pill,
} from "../../components/ui";
import {
  type Challenge,
  type Credentials,
  type Session,
  type Summary,
  format,
  languageName,
  request,
  RequestError,
} from "../../components/types";

const Workspace = dynamic(
  () => import("../../components/workspace").then((mod) => mod.Workspace),
  {
    loading: () => <DoodleLoading label="Opening your assessment…" centered />,
  },
);
const Admin = dynamic(
  () => import("../../components/management").then((mod) => mod.Admin),
  {
    loading: () => <DoodleLoading label="Opening challenge setup…" centered />,
  },
);
const Evaluate = dynamic(
  () => import("../../components/management").then((mod) => mod.Evaluate),
  { loading: () => <DoodleLoading label="Opening scorecards…" centered /> },
);
const RoleGate = dynamic(
  () => import("../../components/management").then((mod) => mod.RoleGate),
  {
    loading: () => <DoodleLoading label="Opening workspace access…" centered />,
  },
);

const entries = [
  { id: "home", label: "Overview", icon: LayoutGrid },
  { id: "candidate", label: "Candidate workspace", icon: Code2 },
];
const legacyEntries = [
  ...entries,
  { id: "admin", label: "Challenge setup", icon: Settings2 },
  { id: "evaluation", label: "Scorecards", icon: BarChart3 },
];

export default function Page() {
  const [page, setPage] = useState("home");
  const [challenges, setChallenges] = useState<Challenge[]>([]);
  const [open, setOpen] = useState<Challenge>();
  const [session, setSession] = useState<Session>();
  const [credentials, setCredentials] = useState<Credentials>();
  const [name, setName] = useState("");
  const [provider, setProvider] = useState(false);
  const [info, setInfo] = useState(false);
  const [key, setKey] = useState("");
  const [workspace, setWorkspace] = useState("");
  const [admin, setAdmin] = useState<Challenge[]>();
  const [evaluation, setEvaluation] = useState<Summary[]>();
  const [error, setError] = useState("");
  const [joinError, setJoinError] = useState("");
  const [joining, setJoining] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [online, setOnline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [restoring, setRestoring] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [drive, setDrive] = useState(false);
  const [accountSession, setAccountSession] = useState(false);
  const [libraryAttempt, setLibraryAttempt] = useState(false);
  const [legacy, setLegacy] = useState(false);

  function refresh() {
    return request<Challenge[]>("/challenges").then((result) => {
      setChallenges(result);
      setOnline(true);
      setLoadFailed(false);
      return result;
    });
  }
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const id = params.get("id");
    const fromAccount = params.get("account") === "1";
    const fromDrive = params.get("drive") === "1";
    const fromLibrary = params.get("attempt") === "1";
    const invited = fromDrive || fromAccount || fromLibrary;
    const storageKey = fromAccount
      ? "proofloop-account-session"
      : fromDrive
        ? "proofloop-drive-session"
        : "proofloop-session";
    setDrive(invited);
    setAccountSession(fromAccount);
    setLibraryAttempt(fromLibrary);
    setLegacy(params.get("mode") === "legacy");
    let retry: ReturnType<typeof setTimeout> | undefined;
    let resumeRetry: ReturnType<typeof setTimeout> | undefined;
    let disposed = false;
    async function loadChallenges(attempt = 0) {
      try {
        await refresh();
        if (!disposed) setLoading(false);
      } catch (failure) {
        if (disposed) return;
        if (
          failure instanceof RequestError &&
          failure.retryAfter > 0 &&
          attempt < 30
        ) {
          retry = setTimeout(
            () => void loadChallenges(attempt + 1),
            failure.retryAfter * 1000,
          );
        } else {
          setLoadFailed(true);
          setError((failure as Error).message);
          setLoading(false);
        }
      }
    }
    if (invited) setPage("candidate");
    else void loadChallenges();
    let saved: Credentials | null = null;
    try {
      saved = JSON.parse(
        sessionStorage.getItem(storageKey) || "null",
      ) as Credentials | null;
    } catch {
      // Unreadable browser storage cannot resume a guest attempt.
    }
    const accountAttempt = fromAccount && isAttemptId(id) ? id : null;
    const resume =
      saved &&
      isAttemptId(saved.id) &&
      typeof saved.access === "string" &&
      (!id || saved.id === id)
        ? saved
        : null;
    async function restore(attempt = 0) {
      try {
        let credentials: Credentials;
        let result: Session;
        if (accountAttempt) {
          const opened = await request<{ access: string; session: Session }>(
            "/candidate/attempts/" + accountAttempt,
          );
          credentials = { id: opened.session.id, access: opened.access };
          result = opened.session;
        } else {
          if (!resume) return;
          credentials = resume;
          result = await request<Session>("/sessions/" + resume.id, {
            access: resume.access,
          });
        }
        if (disposed) return;
        setCredentials(credentials);
        setSession(result);
        setRestoring(false);
        setOnline(true);
        setPage("candidate");
        if (invited) setLoading(false);
      } catch (failure) {
        if (disposed) return;
        if (
          failure instanceof RequestError &&
          failure.status === 401 &&
          accountAttempt
        ) {
          location.replace(signInPath(attemptPath("account", accountAttempt)));
          return;
        }
        if (!(failure instanceof RequestError) || (failure.status ?? 0) >= 500 || failure.status === 429) {
          setRestoring(true);
          resumeRetry = setTimeout(
            () => void restore(attempt + 1),
            failure instanceof RequestError && failure.retryAfter
              ? failure.retryAfter * 1000
              : Math.min(12000, 1800 * (attempt + 1)),
          );
          return;
        }
        setRestoring(false);
        if (invited) {
          setError((failure as Error).message);
          setLoading(false);
        }
      }
    }
    function resumeOnline() {
      if (resumeRetry) {
        clearTimeout(resumeRetry);
        resumeRetry = undefined;
        void restore();
      }
    }
    window.addEventListener("online", resumeOnline);
    if (accountAttempt || resume) {
      setLoading(true);
      void restore();
    }
    else if (invited) setLoading(false);
    return () => {
      disposed = true;
      window.removeEventListener("online", resumeOnline);
      if (retry) clearTimeout(retry);
      if (resumeRetry) clearTimeout(resumeRetry);
    };
  }, []);

  function go(value: string) {
    setPage(value);
    setMobile(false);
    setError("");
  }
  function choose(challenge: Challenge) {
    setOpen(challenge);
    setJoinError("");
    setName("");
  }
  function settings() {
    setKey(sessionStorage.getItem("proofloop-groq") || "");
    setProvider(true);
  }

  async function join() {
    if (!open) return;
    setJoining(true);
    setJoinError("");
    try {
      const result = await request<{ access: string; session: Session }>(
        "/challenges/" + open.id + "/join",
        { method: "POST", data: { candidate: name } },
      );
      const data = { id: result.session.id, access: result.access };
      sessionStorage.setItem("proofloop-session", JSON.stringify(data));
      setCredentials(data);
      setSession(result.session);
      setOpen(undefined);
      if (location.search) history.replaceState(null, "", location.pathname);
      go("candidate");
    } catch (failure) {
      setJoinError((failure as Error).message);
    } finally {
      setJoining(false);
    }
  }

  async function unlock(value: string, target: string) {
    if (target === "admin")
      setAdmin(
        await request<Challenge[]>("/admin/challenges", { workspace: value }),
      );
    else
      setEvaluation(
        await request<Summary[]>("/evaluation", { workspace: value }),
      );
    setWorkspace(value);
  }

  function navigate(value: string) {
    if (!legacy && value === "admin") {
      location.assign("/workspace");
      return;
    }
    go(value);
    if (workspace && (value === "admin" || value === "evaluation"))
      unlock(workspace, value).catch(() => {
        if (value === "admin") setAdmin(undefined);
        else setEvaluation(undefined);
      });
  }

  return (
    <div
      className={
        "shell practice-shell " +
        (page === "candidate" && session ? "wide" : "")
      }
    >
      <header className="topbar">
        <div className="product-nav">
          <Logo />
          {!drive && (
            <>
              <button
                className="icon-btn menu-btn"
                onClick={() => setMobile(!mobile)}
                aria-expanded={mobile}
                aria-controls="workspace-navigation"
                aria-label="Toggle menu"
              >
                {mobile ? <X size={20} /> : <Menu size={20} />}
              </button>
              <nav
                id="workspace-navigation"
                className={mobile ? "app-nav is-open" : "app-nav"}
                aria-label="Workspace"
              >
                {(legacy ? legacyEntries : entries).map((entry) => (
                  <button
                    key={entry.id}
                    aria-current={entry.id === page ? "page" : undefined}
                    onClick={() => navigate(entry.id)}
                  >
                    <entry.icon size={16} />
                    {entry.label}
                  </button>
                ))}
              </nav>
            </>
          )}
        </div>
        <div className="utility-nav">
          {accountSession && (
            <Link className="session-back-link" href="/workspace">
              My assessments
            </Link>
          )}
          {libraryAttempt && (
            <Link className="session-back-link" href="/assessments">
              Assessment library
            </Link>
          )}
          {drive && !accountSession && !libraryAttempt && (
            <Link className="session-back-link" href="/join">
              Candidate check-in
            </Link>
          )}
          <span className="service-state" role="status">
            {online ? "API online" : loadFailed ? "API offline" : "Connecting"}
          </span>
          <button
            className="icon-btn"
            onClick={settings}
            aria-label="Provider settings"
            title="Provider settings"
          >
            <Settings2 size={18} />
          </button>
          <button
            className="icon-btn"
            onClick={() => setInfo(true)}
            aria-label="Assessment guide"
            title="Assessment guide"
          >
            <CircleHelp size={18} />
          </button>
        </div>
      </header>
      <div className="body">
        <main className="main">
          <ErrorBox error={error} />
          {page === "home" && (
            <Home
              challenges={challenges}
              open={choose}
              navigate={navigate}
              loading={loading}
              failed={loadFailed}
              legacy={legacy}
            />
          )}
          {page === "candidate" &&
            (session && credentials ? (
              <Workspace
                key={session.id}
                incoming={session}
                credentials={credentials}
                update={setSession}
                provider={settings}
              />
            ) : drive || restoring ? (
              <div className="page-heading">
                <h1>Assessment workspace</h1>
                {loading ? (
                  <DoodleLoading label={restoring ? "Waiting for a connection to restore your assessment…" : "Opening your assessment…"} />
                ) : (
                  <Link
                    href={
                      accountSession
                        ? "/workspace"
                        : libraryAttempt
                          ? "/assessments"
                          : "/join"
                    }
                  >
                    {accountSession
                      ? "Return to my assessments"
                      : libraryAttempt
                        ? "Return to assessment library"
                        : "Return to candidate check-in"}
                  </Link>
                )}
              </div>
            ) : (
              <>
                <div className="page-heading">
                  <h1>Choose an assessment</h1>
                  <p>Use a desktop with a camera and mic. Your timer starts after room, desk and full-screen checks.</p>
                </div>
                <div className="challenge-list">
                  {challenges.map((c) => (
                    <ChallengeCard
                      key={c.id}
                      challenge={c}
                      onClick={() => choose(c)}
                    />
                  ))}
                </div>
              </>
            ))}
          {page === "admin" &&
            (admin ? (
              <Admin
                key={"admin-" + workspace}
                workspace={workspace}
                initial={admin}
                changed={() => {
                  void refresh();
                }}
              />
            ) : (
              <RoleGate
                key="admin"
                role="Administrator"
                login={(value) => unlock(value, "admin")}
              />
            ))}
          {page === "evaluation" &&
            (evaluation ? (
              <Evaluate
                key={"evaluator-" + workspace}
                workspace={workspace}
                initial={evaluation}
              />
            ) : (
              <RoleGate
                key="evaluator"
                role="Evaluator"
                login={(value) => unlock(value, "evaluation")}
              />
            ))}
        </main>
      </div>
      {open && (
        <Modal title={open.title} close={() => setOpen(undefined)}>
          <p>{open.description}</p>
          <div className="join-meta">
            <Pill>
              <Timer size={14} />
              {open.minutes} minutes
            </Pill>
            <Pill>
              <Zap size={14} />
              {format(open.budget)} tokens
            </Pill>
            <Pill>{languageName(open.language)}</Pill>
          </div>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void join();
            }}
          >
            <label>
              Candidate name
              <input
                maxLength={80}
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Enter your name"
                autoComplete="name"
              />
            </label>
            <p>
              Your timer begins when you start. Prompts, revisions, runs, and
              tab or paste events are recorded for evaluator review.
            </p>
            <ErrorBox error={joinError} />
            {joining && (
              <DoodleLoading label="Getting your assessment ready…" />
            )}
            <div className="modal-actions">
              <button
                type="button"
                className="btn secondary"
                onClick={() => setOpen(undefined)}
              >
                Cancel
              </button>
              <button className="btn primary" disabled={joining}>
                {joining ? "Opening…" : "Open system check"}
              </button>
            </div>
          </form>
        </Modal>
      )}
      {provider && (
        <Modal title="Provider settings" close={() => setProvider(false)}>
          <p>
            Use a Groq API key for live code generation when the assessment host
            hasn’t configured one. The key stays in this browser tab’s session
            storage and is sent with your AI requests.
          </p>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (key.trim())
                sessionStorage.setItem("proofloop-groq", key.trim());
              else sessionStorage.removeItem("proofloop-groq");
              setProvider(false);
            }}
          >
            <label>
              Groq API key
              <input
                value={key}
                onChange={(e) => setKey(e.target.value)}
                type="password"
                autoComplete="off"
                placeholder="gsk_…"
              />
            </label>
            <div className="modal-actions">
              <a
                href="https://console.groq.com/keys"
                target="_blank"
                rel="noreferrer"
              >
                Get a Groq key
              </a>
              <button className="btn primary">Save settings</button>
            </div>
          </form>
        </Modal>
      )}
      {info && (
        <Modal title="Assessment guide" close={() => setInfo(false)}>
          <p>
            Start with the challenge brief and ask the AI for a focused
            implementation. Review the proposed changes before applying them.
          </p>
          <p>
            Run public tests, attach a failure when useful, and submit the
            build. A full pass introduces a controlled regression. Attach the
            public failure and explain the mismatch to the assistant before
            testing a repair.
          </p>
          <p>
            Scorecards include prompt quality (40), improvement (10), build
            tests (30), and debug tests (20). Token use appears alongside the
            score.
          </p>
        </Modal>
      )}
    </div>
  );
}
