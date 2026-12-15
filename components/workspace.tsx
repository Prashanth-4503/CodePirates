"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Image from "next/image";
import { loader, type Monaco } from "@monaco-editor/react";
import {
  Bot,
  Check,
  ChevronDown,
  CircleAlert,
  Clock3,
  Code2,
  FileCode2,
  GitBranch,
  LockKeyhole,
  Play,
  Send,
  ShieldCheck,
  Sparkles,
  Terminal,
  Zap,
} from "lucide-react";
import {
  type Credentials,
  type Estimate,
  type Revision,
  type Session,
  type TestCase,
  type Turn,
  format,
  json,
  languageName,
  request,
  requestWhenReady,
  RequestError,
  stageName,
  time,
} from "./types";
import { ErrorBox, Modal, Pill, ScoreTiles, TokenCard } from "./ui";
import { DoodleLoading } from "./doodle-loading";
import { PracticeFeedback } from "./practice-feedback";
import { AssessmentProctor, useAssessmentProctor } from "./assessment-proctor";
import { AppealForm } from "./proctoring-review";

type SavedPrompt = {
  stage: string;
  text: string;
  revision?: string;
  evidence: string;
  requestId?: string;
};

type IntegrityEvent = {
  id: string;
  type: "Tab switched" | "Paste blocked" | "Connection lost" | "Connection restored";
  observed_at: number;
};

function readBrowser<T>(key: string, fallback: T): T {
  try {
    return JSON.parse(localStorage.getItem(key) || "null") ?? fallback;
  } catch {
    return fallback;
  }
}

function writeBrowser(key: string, value: unknown) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Server revisions and receipts remain authoritative when storage is unavailable.
  }
}

loader.config({ paths: { vs: "/monaco/vs" } });
const Editor = dynamic(
  () => import("@monaco-editor/react").then((m) => m.Editor),
  {
    ssr: false,
    loading: () => (
      <div className="editor-loading">
        <DoodleLoading label="Loading code…" />
      </div>
    ),
  },
);
function defineEditorTheme(monaco: Monaco) {
  monaco.editor.defineTheme("proofloop", {
    base: "vs",
    inherit: true,
    rules: [
      { token: "keyword", foreground: "5338AE" },
      { token: "string", foreground: "2A634F" },
      { token: "comment", foreground: "686178", fontStyle: "italic" },
      { token: "number", foreground: "924130" },
    ],
    colors: {
      "editor.background": "#FFFFFF70",
      "editorGutter.background": "#FFFFFF70",
      "editor.foreground": "#252438",
      "editor.lineHighlightBackground": "#F2EEFA",
      "editorLineNumber.foreground": "#706880",
      "editorLineNumber.activeForeground": "#4334A6",
      "editor.selectionBackground": "#E3D9FE",
      "editorCursor.foreground": "#403ACB",
    },
  });
}

function CodeDiff({ original, modified, language }: { original: string; modified: string; language: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(true);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    let closed = false;
    let release: (() => void) | undefined;
    loader.init().then((monaco) => {
      if (closed || !host.current) return;
      defineEditorTheme(monaco);
      const editor = monaco.editor.createDiffEditor(host.current, {
        theme: "proofloop",
        readOnly: true,
        domReadOnly: true,
        originalEditable: false,
        automaticLayout: true,
        renderSideBySide: false,
        minimap: { enabled: false },
      });
      const before = monaco.editor.createModel(original, language);
      const after = monaco.editor.createModel(modified, language);
      editor.setModel({ original: before, modified: after });
      release = () => {
        editor.setModel(null);
        editor.dispose();
        before.dispose();
        after.dispose();
      };
      setLoading(false);
    }).catch(() => {
      if (!closed) {
        setUnavailable(true);
        setLoading(false);
      }
    });
    return () => {
      closed = true;
      release?.();
    };
  }, [language, modified, original]);

  return (
    <div>
      {loading && <DoodleLoading label="Loading changes…" />}
      {unavailable && <pre>{modified}</pre>}
      <div ref={host} style={{ height: unavailable ? 0 : 350 }} />
    </div>
  );
}
const instructions =
  "Describe the change you want, or attach a failing test for targeted help.";

function TestRows({
  rows,
  attach,
  selected,
}: {
  rows: TestCase[];
  attach?: (id: string) => void;
  selected?: string;
}) {
  return (
    <div className="test-list">
      {rows.map((row) => (
        <details className="test" key={row.id}>
          <summary>
            <span
              className={
                row.passed === undefined
                  ? "test-symbol"
                  : row.passed
                    ? "test-symbol pass"
                    : "test-symbol fail"
              }
            >
              {row.passed === undefined ? (
                <Terminal size={13} />
              ) : row.passed ? (
                <Check size={14} />
              ) : (
                <CircleAlert size={14} />
              )}
            </span>
            {row.name}
            <ChevronDown className="test-arrow" size={14} />
          </summary>
          <div className="test-detail">
            <code>Input {json(row.args)}</code>
            <code>Expected {json(row.expected)}</code>
            {row.passed !== undefined && <code>Actual {json(row.actual)}</code>}
            {row.error && <p>{row.error}</p>}
            {!row.passed && row.passed !== undefined && attach && (
              <button
                className="btn secondary tiny"
                onClick={() => attach(row.id)}
              >
                {selected === row.id ? "Attached" : "Attach to prompt"}
              </button>
            )}
          </div>
        </details>
      ))}
    </div>
  );
}

export function Workspace({
  incoming,
  credentials,
  update,
  provider,
}: {
  incoming: Session;
  credentials: Credentials;
  update: (s: Session) => void;
  provider: () => void;
}) {
  const [session, setSession] = useState(incoming);
  const [file, setFile] = useState(
    incoming.stage === "debug" ? "adapter" : "solution",
  );
  const [leftTab, setLeftTab] = useState("Brief");
  const [draft, setDraft] = useState("");
  const [attached, setAttached] = useState("");
  const [estimate, setEstimate] = useState<Estimate>();
  const [proposal, setProposal] = useState<Turn>();
  const [snapshot, setSnapshot] = useState<Revision>();
  const [busy, setBusy] = useState("");
  const [reconnecting, setReconnecting] = useState(false);
  const [restored, setRestored] = useState(false);
  const [error, setError] = useState(incoming.submission?.error || "");
  const [promptError, setPromptError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [clock, setClock] = useState(() => performance.now());
  const [retryAt, setRetryAt] = useState(0);
  const cooldown = Math.max(0, Math.ceil((retryAt - clock) / 1000));
  const [clockOffset, setClockOffset] = useState(() =>
    (incoming.server_now ? incoming.server_now * 1000 : Date.now()) - performance.now(),
  );
  const [pasteNotice, setPasteNotice] = useState<"code" | "prompt">();
  const actionInFlight = useRef(false);
  const pendingPrompt = useRef<SavedPrompt | null>(null);
  const seenRevision = useRef(incoming.session_revision);
  const flushingIntegrity = useRef(false);
  const workspace = useRef<HTMLDivElement>(null);
  const chatBottom = useRef<HTMLDivElement>(null);
  const sid = "/sessions/" + credentials.id;
  const access = credentials.access;
  const draftKey = "proofloop-prompt:" + credentials.id;
  const integrityKey = "proofloop-integrity:" + credentials.id;
  const practice = !!session.practice && !session.proctor;
  const active = session.stage === "build" || session.stage === "debug";
  const { code, adapter } = session;
  const revisionId = session.revisions.at(-1)?.id;
  const latest = session.published_runs.at(-1);
  const seconds = Math.max(
    0,
    Math.ceil((session.deadline * 1000 - clock - clockOffset) / 1000),
  );
  const timer =
    String(Math.floor(seconds / 60)).padStart(2, "0") +
    ":" +
    String(seconds % 60).padStart(2, "0");

  const timedOut = seconds <= 0;
  const receive = useCallback(
    (next: Session) => {
      if (next.session_revision !== undefined) {
        if (seenRevision.current !== undefined && next.session_revision < seenRevision.current) return;
        seenRevision.current = next.session_revision;
      }
      if (next.stage !== session.stage && next.stage === "debug") {
        setConfirm(false);
        setFile("adapter");
        setDraft("");
      }
      if (next.stage !== session.stage || next.revisions.at(-1)?.id !== revisionId) {
        setAttached("");
        setProposal(undefined);
      }
      setSession(next);
      if (
        pendingPrompt.current?.requestId &&
        next.turns.some((turn) => turn.request_id === pendingPrompt.current?.requestId)
      ) {
        const completed = pendingPrompt.current;
        setDraft((text) => text === completed?.text ? "" : text);
        setPromptError("");
        pendingPrompt.current = null;
      }
      setReconnecting(false);
      const now = performance.now();
      if (next.server_now) setClockOffset(next.server_now * 1000 - now);
      setClock(now);
      update(next);
    },
    [revisionId, session.stage, update],
  );
  const proctor = useAssessmentProctor({
    sid, access, status: session.proctor, monitored: session.stage === "setup" || (active && !timedOut),
    candidate: session.candidate, onSession: receive,
  });
  const latestPass = useRef(proctor.pass);
  latestPass.current = proctor.pass;
  const showCheck = proctor.guarded && Boolean(session.proctor);

  useEffect(() => {
    const saved = readBrowser<SavedPrompt | null>(draftKey, null);
    if (saved?.stage === session.stage && !session.turns.some((turn) => saved.requestId && turn.request_id === saved.requestId)) {
      setDraft(saved.text);
      if (saved.revision === revisionId) {
        setAttached(saved.evidence);
        pendingPrompt.current = saved.requestId ? saved : null;
      }
    }
    setRestored(true);
    // The composer is keyed to the attempt, so restore only on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey]);

  useEffect(() => {
    if (!restored) return;
    const requestId = pendingPrompt.current?.text === draft ? pendingPrompt.current?.requestId : undefined;
    writeBrowser(draftKey, active && draft.trim()
      ? { stage: session.stage, text: draft, revision: revisionId, evidence: attached, requestId }
      : null);
  }, [active, attached, draft, draftKey, restored, revisionId, session.stage]);

  useEffect(() => {
    const id = window.setInterval(() => setClock(performance.now()), 500);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if ((!active && !session.busy && session.stage !== "setup") || busy) return;
    const controller = new AbortController();
    let timer: number;
    let polling = false;

    async function poll() {
      if (polling || controller.signal.aborted || actionInFlight.current) return;
      polling = true;
      try {
        const next = await request<Session>(sid, {
          access,
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(18_000)]),
        });
        if (controller.signal.aborted || actionInFlight.current) return;
        receive(next);
        if (
          next.submission?.state === "failed" &&
          session.submission?.state === "working"
        ) {
          setError(
            next.submission.error ||
              "Evaluation interrupted. Try submitting again.",
          );
        }
        if (next.busy || next.stage === "build" || next.stage === "debug" || next.stage === "setup")
          timer = window.setTimeout(poll, (next.busy || timedOut ? 1800 : 15000) + Math.random() * 700);
      } catch (failure) {
        if (controller.signal.aborted) return;
        if (
          failure instanceof RequestError &&
          [401, 403, 404].includes(failure.status ?? 0)
        ) {
          setError(failure.message);
          return;
        }
        setReconnecting(true);
        timer = window.setTimeout(
          poll,
          failure instanceof RequestError && failure.retryAfter
            ? failure.retryAfter * 1000
            : navigator.onLine ? 2500 : 10000,
        );
      } finally {
        polling = false;
      }
    }

    function now() {
      window.clearTimeout(timer);
      void poll();
    }
    function visible() {
      if (!document.hidden) now();
    }
    window.addEventListener("online", now);
    document.addEventListener("visibilitychange", visible);
    timer = window.setTimeout(poll, (session.busy || timedOut ? 700 : 12500) + Math.random() * 500);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      window.removeEventListener("online", now);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [
    access,
    active,
    busy,
    receive,
    session.busy,
    session.stage,
    session.submission?.state,
    sid,
    timedOut,
  ]);

  useEffect(() => {
    setEstimate(undefined);
    if (!draft.trim() || !active || timedOut || reconnecting || busy || proctor.guarded) return;
    let current = true;
    const pending = window.setTimeout(() => {
      request<Estimate>(sid + "/estimate", {
        access,
        proctor: proctor.pass,
        method: "POST",
        data: { prompt: draft, evidence_id: attached || null },
      })
        .then((quote) => {
          if (current) setEstimate(quote);
        })
        .catch(() => {});
    }, 450);
    return () => {
      current = false;
      window.clearTimeout(pending);
    };
  }, [
    draft,
    attached,
    sid,
    access,
    active,
    session.stage,
    revisionId,
    session.used,
    timedOut,
    reconnecting,
    busy,
    proctor.guarded,
    proctor.pass,
  ]);

  const flushIntegrity = useCallback(async () => {
    if (practice || flushingIntegrity.current || !navigator.onLine) return;
    flushingIntegrity.current = true;
    try {
      for (const item of readBrowser<IntegrityEvent[]>(integrityKey, [])) {
        await request(sid + "/integrity", {
          access, method: "POST", data: item, signal: AbortSignal.timeout(11000),
        });
        const left = readBrowser<IntegrityEvent[]>(integrityKey, []).filter((row) => row.id !== item.id);
        writeBrowser(integrityKey, left.length ? left : null);
      }
    } catch {
      // Retry on reconnect. The server deduplicates acknowledged IDs.
    } finally {
      flushingIntegrity.current = false;
    }
  }, [access, integrityKey, practice, sid]);

  const integrity = useCallback(
    (type: IntegrityEvent["type"]) => {
      if (practice || !active || timedOut) return;
      const item = { id: crypto.randomUUID(), type, observed_at: (performance.now() + clockOffset) / 1000 };
      writeBrowser(integrityKey, [...readBrowser<IntegrityEvent[]>(integrityKey, []).slice(-79), item]);
      void flushIntegrity();
    },
    [active, clockOffset, flushIntegrity, integrityKey, practice, timedOut],
  );

  useEffect(() => {
    function offline() {
      setReconnecting(true);
      integrity("Connection lost");
    }
    function online() {
      integrity("Connection restored");
      void flushIntegrity();
    }
    if (!navigator.onLine) setReconnecting(true);
    void flushIntegrity();
    window.addEventListener("offline", offline);
    window.addEventListener("online", online);
    const timer = practice ? undefined : window.setInterval(() => void flushIntegrity(), 20000);
    return () => {
      window.removeEventListener("offline", offline);
      window.removeEventListener("online", online);
      window.clearInterval(timer);
    };
  }, [flushIntegrity, integrity, practice]);

  const blockPaste = useCallback(
    (field: "code" | "prompt") => {
      setPasteNotice(field);
      if (session.proctor) proctor.flag("text_insert");
      else integrity("Paste blocked");
    },
    [integrity, proctor.flag, session.proctor],
  );

  useEffect(() => {
    const root = workspace.current;
    if (!root || !active || practice) return;
    const visibility = () => {
      if (document.hidden && !session.proctor) integrity("Tab switched");
    };
    function intercept(event: Event) {
      const target = event.target;
      if (!(target instanceof Element)) return;
      if (session.proctor && (event.type === "copy" || event.type === "cut" || event.type === "contextmenu")) {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (event.type !== "contextmenu") proctor.flag("clipboard");
        return;
      }
      const field = target.closest(".protected-editor")
        ? "code"
        : target.closest(".composer textarea")
          ? "prompt"
          : null;
      if (!field) return;
      if (event.type === "beforeinput") {
        const input = event as InputEvent;
        const clipboard = /^(?:insertFromPaste|insertFromDrop)/.test(input.inputType);
        const bulk = session.proctor && input.inputType === "insertText" && !input.isComposing &&
          (input.data?.length ?? 0) >= 6;
        if (!clipboard && !bulk) return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
      blockPaste(field);
    }
    const events = ["paste", "drop", "beforeinput", "copy", "cut", "contextmenu"];
    events.forEach((event) => root.addEventListener(event, intercept, true));
    document.addEventListener("visibilitychange", visibility);
    return () => {
      events.forEach((event) =>
        root.removeEventListener(event, intercept, true),
      );
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [active, blockPaste, integrity, practice, proctor.flag, session.proctor]);

  useEffect(() => {
    chatBottom.current?.scrollIntoView({
      block: "nearest",
      behavior: "smooth",
    });
  }, [session.turns.length]);

  async function act(label: string, path: string, data?: unknown) {
    if (actionInFlight.current || disabled) return;
    actionInFlight.current = true;
    const submissionId = path.startsWith("/submit")
      ? crypto.randomUUID()
      : null;
    setError("");
    if (path === "/prompt") setPromptError("");
    setBusy(label);
    try {
      const result = await requestWhenReady<Session>(sid + path, {
        access,
        proctor: proctor.pass,
        method: "POST",
        signal: AbortSignal.timeout(path === "/run" ? 150_000 : 95_000),
        latestPass: () => latestPass.current,
        retryUntil: session.deadline * 1000 - clockOffset,
        onCapacityWait: () => setBusy(path === "/run" ? "Waiting for a test runner. Retrying automatically…" : "AI is busy. Retrying your saved prompt…"),
        data: submissionId || path === "/run"
          ? { revision_id: revisionId, stage: session.stage, request_id: submissionId ?? crypto.randomUUID() }
          : data,
        groq:
          path === "/prompt"
            ? sessionStorage.getItem("proofloop-groq") || undefined
            : undefined,
      });
      receive(result);
      if (submissionId && result.submission?.state === "failed")
        setError(result.submission.error || "");
      if (path === "/prompt") {
        setDraft("");
        setAttached("");
      }
      if (path.startsWith("/apply")) setProposal(undefined);
    } catch (failure) {
      const problem = failure as Error;
      const mayHaveReachedServer =
        !(failure instanceof RequestError) ||
        failure.status === 409 ||
        (failure.status ?? 0) >= 500;
      const current = mayHaveReachedServer
        ? await request<Session>(sid, { access, signal: AbortSignal.timeout(9000) }).catch(() => null)
        : null;
      if (mayHaveReachedServer && !current) setReconnecting(true);
      const matchedSubmission = Boolean(
        submissionId && current?.submission?.id === submissionId,
      );
      const promptId = path === "/prompt" ? pendingPrompt.current?.requestId : null;
      const matchedPrompt = Boolean(
        promptId && current?.turns.some((turn) => turn.request_id === promptId),
      );
      if (
        current &&
        (current.busy ||
          current.stage !== session.stage ||
          current.revisions.at(-1)?.id !== revisionId ||
          matchedSubmission ||
          matchedPrompt)
      ) {
        receive(current);
      }
      if (matchedPrompt) {
        setDraft("");
        setAttached("");
      } else if (
        matchedSubmission ||
        (submissionId && current && current.stage !== session.stage)
      ) {
        setError(current?.submission?.error || "");
      } else if (path === "/prompt") {
        if (failure instanceof RequestError && failure.status === 429) {
          const wait = Math.max(1, failure.retryAfter || 5);
          setRetryAt(performance.now() + (wait + Math.random() * 2) * 1000);
          setPromptError("");
        } else setPromptError(problem.message);
      } else {
        setError(problem.message);
      }
    } finally {
      actionInFlight.current = false;
      setBusy("");
    }
  }

  function send() {
    if (cooldown || disabled || !draft.trim() || estimate?.budget?.can_send === false) return;
    const saved = pendingPrompt.current;
    const requestId = saved?.text === draft && saved?.revision === revisionId && saved?.evidence === attached
      ? saved.requestId || crypto.randomUUID()
      : crypto.randomUUID();
    pendingPrompt.current = { stage: session.stage, text: draft, revision: revisionId, evidence: attached, requestId };
    writeBrowser(draftKey, pendingPrompt.current);
    void act("Generating proposal…", "/prompt", { prompt: draft, evidence_id: attached || null, request_id: requestId, revision_id: revisionId });
  }

  const disabled = !!busy || session.busy || !active || timedOut || reconnecting || proctor.guarded;
  const runningLabel =
    busy ||
    (session.submission?.state === "working"
      ? session.submission.waiting ? "Revision saved. Waiting for a grader…" : "Revision saved. Running checks…"
      : session.busy
        ? "Waiting for the assessment to finish…"
        : "");
  const debug = session.stage === "debug";
  const ext = session.challenge.language === "javascript" ? "js" : "py";
  const currentRun = latest?.revision_id === revisionId && latest?.stage === session.stage;
  const allPassed = latest && (!active || currentRun) && latest.counts.passed === latest.counts.total;

  return (
    <div className="assessment" ref={workspace}>
      {session.proctor && (session.stage === "setup" || (active && !timedOut)) && (
        <AssessmentProctor status={session.proctor} proctor={proctor} timedOut={timedOut} remaining={timer} />
      )}
      {!showCheck && (
      <>
      <header className="assessment-heading">
        <div className="assessment-identity">
          <h1>{session.challenge.title}</h1>
          <p className="assessment-meta">
            {session.candidate}, {languageName(session.challenge.language)}
            <span>{practice ? "Practice · " : ""}Challenge v{session.challenge.version}</span>
          </p>
        </div>
        <div className="assessment-status">
          <Pill
            tone={debug ? "amber" : session.stage === "complete" ? "green" : ""}
          >
            {stageName(session.stage)}
          </Pill>
          <div className="assessment-test-state" role="status">
            {latest ? (
              <a
                className={allPassed ? "all-passed" : "has-failures"}
                href="#assessment-test-results"
                aria-label={
                  "View latest test results. " +
                  latest.counts.passed +
                  " of " +
                  latest.counts.total +
                  " passed."
                }
              >
                {allPassed ? <Check size={15} /> : <CircleAlert size={15} />}
                {latest.counts.passed}/{latest.counts.total} passed
              </a>
            ) : (
              <span>
                <Terminal size={15} /> Tests not run
              </span>
            )}
          </div>
        </div>
        <div className="session-controls">
          <div
            className={"timer " + (seconds < 120 && active ? "low" : "")}
            role="timer"
            aria-label={active ? "Time remaining" : "Assessment ended"}
          >
            <Clock3 size={16} />
            {active ? timer : "Ended"}
          </div>
          {active && (
            <button
              type="button"
              className="studio-btn quiet finish-assessment"
              aria-label="End attempt now"
              disabled={disabled}
              onClick={() => setConfirm(true)}
            >
              <Image
                src="/doodles/finish.webp"
                width={26}
                height={20}
                alt=""
                unoptimized
              />
              <span className="finish-label">End attempt now</span>
              <span className="finish-label-short" aria-hidden="true">
                End now
              </span>
            </button>
          )}
        </div>
      </header>
      <ErrorBox error={error} />
      {active && (timedOut || reconnecting) && (
        <div className="phase-banner" role="status">
          <Clock3 size={20} />
          <div>
            <strong>{timedOut ? "Time is up. Finalizing your assessment." : "Connection interrupted"}</strong>
            <span>
              {timedOut
                ? "ProofLoop evaluates your last applied revision. Reconnect to see the receipt."
                : "Your applied code is saved on the server. You can keep writing your prompt while we reconnect. The timer continues."}
            </span>
          </div>
        </div>
      )}
      {session.stage === "debug" && (
        <div className="phase-banner">
          <GitBranch size={20} />
          <div>
            <strong>A regression has been introduced.</strong>
            <span>
              Review the failing case, explain the mismatch to the assistant,
              and test the adapter repair. The passing solution is read-only.
            </span>
          </div>
        </div>
      )}
      {session.stage === "disqualified" || session.completion_reason === "not_started" ? (
        <div className="completion" role="status">
          <h2>{session.stage === "disqualified" ? "Assessment disqualified" : "Assessment did not start"}</h2>
          {session.decision?.action === "retest" && <p>Retest issued. Use your new invitation to begin.</p>}
          {session.decision?.action === "reject" && <p>Attempt rejected. Contact your organizer with questions.</p>}
          <p>{session.proctor?.reason || "The check-in window closed before the system check was completed."}</p>
          {session.stage === "disqualified" && !practice && session.decision?.action !== "retest" && (
            <AppealForm sid={sid} access={access} appeal={session.appeal} onSubmitted={receive} />
          )}
        </div>
      ) : !active && (
        <div className="completion">
          <h2>
            {session.stage === "expired"
              ? session.completion_reason === "time_limit" ? "Submitted at the time limit" : "Time is up"
              : "Assessment submitted"}
          </h2>
          {session.decision?.action === "reject" ? <>
            <p>Attempt rejected. Contact your organizer with questions.</p>
            {session.proctor && <AppealForm sid={sid} access={access} appeal={session.appeal} onSubmitted={receive} />}
          </> :
            session.decision?.action === "retest" ? <p>Retest issued. Use your new invitation to begin.</p> :
            session.evaluation_error ? (
              <p role="status">{session.evaluation_error}</p>
            ) : session.finalizing ? (
              <DoodleLoading label="Grading your submission…" />
            ) : (
              <>
                <p>{practice ? "Practice score · unverified" : session.review_required ? "Provisional score · review pending" : "Final score"} <strong>{format(session.score.total)} / 100</strong></p>
                <ScoreTiles score={session.score} />
                {!session.review_required && <PracticeFeedback session={session} practice={practice} />}
              </>
            )}
        </div>
      )}
      {session.stage !== "disqualified" && session.completion_reason !== "not_started" && <div className="workspace-grid">
        <section className="panel left-panel">
          <div className="panel-tabs">
            {["Brief", "History"].map((tab) => (
              <button
                key={tab}
                className={leftTab === tab ? "selected" : ""}
                onClick={() => setLeftTab(tab)}
              >
                {tab}
              </button>
            ))}
          </div>
          <div className="panel-content">
            {leftTab === "Brief" ? (
              <>
                <h2>{session.challenge.title}</h2>
                <p>{session.challenge.description}</p>
                <h3>Public tests</h3>
                <TestRows rows={session.challenge.cases} />
                <div className="muted-note">
                  <LockKeyhole size={14} />
                  {session.challenge.hidden_count} hidden tests run on
                  submission.
                </div>
              </>
            ) : (
              <>
                <h2>Revision history</h2>
                <p>Select a saved revision to see its changes.</p>
                <div className="history-list">
                  {[...session.revisions].reverse().map((r) => (
                    <button onClick={() => setSnapshot(r)} key={r.id}>
                      <GitBranch size={16} />
                      <span>
                        {r.source}
                        <small>
                          {r.id.slice(0, 7)} / {time(r.at)}
                        </small>
                      </span>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </section>
        <section className="panel code-panel">
          <div className="panel-tabs editor-tabs">
            <button
              className={file === "solution" ? "selected" : ""}
              onClick={() => setFile("solution")}
            >
              <FileCode2 size={15} /> solution.{ext}
            </button>
            {session.stage !== "build" && (
              <button
                className={file === "adapter" ? "selected" : ""}
                onClick={() => setFile("adapter")}
              >
                <FileCode2 size={15} /> adapter.{ext}
              </button>
            )}
            <small>{reconnecting ? "Reconnecting…" : "Read only"}</small>
          </div>
          <div className="protected-editor">
            <Editor
              loading={<DoodleLoading label="Loading code…" />}
              height="350px"
              theme="proofloop"
              beforeMount={defineEditorTheme}
              language={session.challenge.language}
              path={sid + "/" + file + "." + ext}
              value={file === "adapter" ? adapter : code}
              options={{
                readOnly: true,
                domReadOnly: true,
                editContext: false,
                contextmenu: false,
                dragAndDrop: false,
                dropIntoEditor: { enabled: false },
                pasteAs: { enabled: false },
                minimap: { enabled: false },
                fontSize: 14,
                padding: { top: 15 },
                scrollBeyondLastLine: false,
                automaticLayout: true,
                tabSize: session.challenge.language === "python" ? 4 : 2,
                ariaLabel: "Assessment code (read only)",
              }}
            />
          </div>
          {active && (
            <p className="assessment-code-note" role="status">
              {pasteNotice === "code"
                ? "Paste blocked. Apply an AI proposal to change this file."
                : "Ask the assistant for changes, then apply its proposal."}
            </p>
          )}
          <div className="editor-actions">
            <span>
              <Terminal size={16} /> Test results
            </span>
            <div>
              <button
                className="btn secondary small"
                disabled={disabled}
                onClick={() => act("Running tests…", "/run")}
              >
                <Play size={14} /> Run public tests
              </button>
              <button
                className="btn primary small"
                disabled={disabled}
                onClick={() => act("Evaluating submission…", "/submit")}
              >
                {session.stage === "debug"
                  ? "Check repair"
                  : "Check build"}
              </button>
            </div>
          </div>
          {active && <p className="assessment-check-hint">
            {debug
              ? "Check repair runs all debug tests. Passing them submits your assessment."
              : "Check build runs public and hidden tests. Pass them all to unlock debugging."}
          </p>}
          <div
            id="assessment-test-results"
            className="results"
            aria-live="polite"
          >
            {runningLabel && runningLabel !== "Generating proposal…" && (
              <div className="running">
                <DoodleLoading label={runningLabel} />
              </div>
            )}
            {latest ? (
              <>
                <div className="test-summary">
                  <Pill
                    tone={
                      latest.counts.passed === latest.counts.total
                        ? "green"
                        : "amber"
                    }
                  >
                    {latest.counts.passed}/{latest.counts.total} passed
                  </Pill>
                  <span>
                    {latest.label} / {time(latest.at)}
                  </span>
                </div>
                <TestRows
                  rows={latest.cases}
                  attach={active && currentRun && !timedOut ? setAttached : undefined}
                  selected={attached}
                />
              </>
            ) : (
              !busy && (
                <p className="empty">
                  Run the public tests to see feedback here.
                </p>
              )
            )}
          </div>
        </section>
        <aside className="assistant-side">
          <TokenCard
            used={session.used}
            budget={session.challenge.budget}
            turns={session.turns}
            hint={estimate?.hint}
            estimate={estimate?.context.compact}
            canSend={estimate?.budget?.can_send}
            settings={provider}
          />
          <section className="panel assistant-panel">
            <div className="assistant-header">
              <span className="soft-icon">
                <Sparkles size={17} />
              </span>
              <div>
                <strong>AI assistant</strong>
                <small>{session.model.replace("openai/", "")} / Groq</small>
              </div>
            </div>
            <div className="chat-log" aria-live="polite">
              {session.turns.length ? (
                session.turns.map((t) => (
                  <div className="chat-turn" key={t.id}>
                    <div className="chat-user">{t.prompt}</div>
                    {t.stage === "debug" && (
                      <small className="chat-context-label">
                        Debug prompt
                        {t.evidence[0] ? " · " + t.evidence[0].name : ""}
                      </small>
                    )}
                    <div className="chat-message">
                      <Bot size={16} />
                      <p>{t.message}</p>
                    </div>
                    {t.code && (
                      <button
                        className="btn secondary tiny"
                        onClick={() => setProposal(t)}
                      >
                        <Code2 size={14} />{" "}
                        {t.stage === "debug"
                          ? "Review adapter repair"
                          : "Review proposal"}
                      </button>
                    )}
                    <details className="receipt">
                      <summary>
                        <Zap size={13} />
                        {format(t.usage.input + t.usage.output)} tokens used
                      </summary>
                      <div>
                        {format(t.usage.input)} input · {format(t.usage.output)}{" "}
                        output
                      </div>
                    </details>
                  </div>
                ))
              ) : (
                <div className="assistant-empty">
                  <Sparkles size={23} />
                  <strong>What should we build?</strong>
                  <p>{instructions}</p>
                </div>
              )}
              <div ref={chatBottom} />
            </div>
            {active ? (
              <div className="composer">
                {busy === "Generating proposal…" && (
                  <DoodleLoading label="Generating proposal…" />
                )}
                {cooldown > 0 && <p className="composer-status">
                  AI capacity reached. Your draft is saved. Try again in {cooldown}s.
                </p>}
                {promptError && (
                  <p className="composer-status composer-error" role="alert">
                    {promptError}{" "}
                    {promptError.includes("Provider settings") && (
                      <button type="button" onClick={provider}>
                        Open provider settings
                      </button>
                    )}
                  </p>
                )}
                {attached && (
                  <button
                    className="attachment"
                    onClick={() => setAttached("")}
                  >
                    Attached:{" "}
                    {latest?.cases.find((c) => c.id === attached)?.name ||
                      attached}{" "}
                    ×
                  </button>
                )}
                <textarea
                  aria-label="Message AI assistant"
                  placeholder={
                    debug
                      ? "Explain the mismatch and request a focused repair…"
                      : "Ask for a change or a test…"
                  }
                  value={draft}
                  readOnly={!!busy || session.busy || timedOut || proctor.guarded}
                  spellCheck={!session.proctor}
                  autoCorrect={session.proctor ? "off" : undefined}
                  autoComplete={session.proctor ? "off" : undefined}
                  maxLength={5000}
                  onChange={(e) => {
                    if (session.proctor && !e.nativeEvent.isTrusted) {
                      blockPaste("prompt");
                      return;
                    }
                    if (session.proctor && !(e.nativeEvent as InputEvent).isComposing)
                      proctor.recordTyping(e.target.value.length - draft.length);
                    setPasteNotice(undefined);
                    setDraft(e.target.value);
                  }}
                  onKeyDown={(e) => {
                    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") send();
                  }}
                />
                {pasteNotice === "prompt" && (
                  <p className="composer-status" role="status">
                    Paste blocked. Type your prompt here.
                  </p>
                )}
                {estimate?.guardrail && (
                  <p className="composer-status" role="status">{estimate.guardrail}</p>
                )}
                <div>
                  <small>
                    {estimate && !estimate.guardrail
                      ? "~" + format(estimate.context.compact) + " input tokens"
                      : "⌘ / Ctrl + Enter"}
                  </small>
                  <button
                    className="icon-btn send"
                    aria-label="Send prompt"
                    disabled={
                      disabled ||
                      cooldown > 0 ||
                      !draft.trim() ||
                      estimate?.budget?.can_send === false
                    }
                    onClick={send}
                  >
                    <Send size={16} />
                  </button>
                </div>
              </div>
            ) : (
              <div className="assistant-locked">
                <ShieldCheck size={15} /> Session ended
              </div>
            )}
          </section>
        </aside>
      </div>}
      {proposal && session.stage !== "disqualified" && (
        <Modal
          title={
            proposal.stage === "debug"
              ? "Review adapter repair"
              : "Review AI proposal"
          }
          close={() => setProposal(undefined)}
        >
          <p>{proposal.message}</p>
          <CodeDiff
            language={session.challenge.language}
            original={proposal.stage === "debug" ? adapter : code}
            modified={proposal.code}
          />
          <div className="modal-actions">
            <button
              className="btn secondary"
              onClick={() => setProposal(undefined)}
            >
              Close
            </button>
            <button
              className="btn primary"
              disabled={
                disabled ||
                session.stage !== (proposal.stage ?? "build") ||
                revisionId !== proposal.revision_id
              }
              onClick={() => act("Applying proposal…", "/apply/" + proposal.id)}
            >
              Apply proposal
            </button>
          </div>
          <ErrorBox error={error} />
        </Modal>
      )}
      {snapshot && (
        <Modal
          title={snapshot.source + " / " + snapshot.id.slice(0, 7)}
          close={() => setSnapshot(undefined)}
        >
          <p>
            {time(snapshot.at)} / Saved revision compared with the current file
          </p>
          <CodeDiff
            language={session.challenge.language}
            original={file === "adapter" ? snapshot.adapter : snapshot.code}
            modified={file === "adapter" ? adapter : code}
          />
        </Modal>
      )}
      {confirm && active && !timedOut && (
        <Modal title={debug ? "End your attempt now?" : "End without debugging?"} close={() => setConfirm(false)}>
          <div className="finish-confirmation">
            <Image
              src="/doodles/finish.webp"
              width={105}
              height={80}
              alt=""
              unoptimized
            />
            <p>
              {debug
                ? "We’ll grade your last applied repair and close this attempt, even if some tests fail. You can’t undo this."
                : "Ending now skips the debug round and earns 0 of 20 debug test points. To keep going, choose Continue working and then Check build."}
            </p>
          </div>
          <div className="modal-actions">
            <button className="btn secondary" onClick={() => setConfirm(false)}>
              Continue working
            </button>
            <button
              className="btn primary"
              disabled={disabled}
              onClick={() => {
                setConfirm(false);
                act("Evaluating submission…", "/submit?final=true");
              }}
            >
              End attempt now
            </button>
          </div>
        </Modal>
      )}
      </>
      )}
    </div>
  );
}
