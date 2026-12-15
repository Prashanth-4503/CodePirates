"use client";

import Link from "next/link";
import Image from "next/image";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  CodeXml,
  ScanLine,
  ShieldCheck,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { PortalBuddy } from "./portal-buddy";
import { Logo } from "./identity";
import { DoodleLoading } from "./doodle-loading";
import { ErrorBox } from "./ui";
import { VerifyEmailNotice } from "./email-verification";
import { GoogleButton, googleMessages, startGoogle } from "./google-sign-in";
import { accountDestination, attemptPath } from "../lib/workspace-routes";
import {
  requestWhenReady,
  type Account,
  type Credentials,
  type Session,
} from "./types";

type CheckIn = {
  name: string;
  opens: number;
  closes: number;
  status: "scheduled" | "open" | "closed";
  candidate: string | null;
  started: boolean;
  training?: boolean;
  can_start?: boolean;
  early_setup?: boolean;
  setup_opens?: number;
  can_resume?: boolean;
  full_duration?: boolean;
  signed_in?: boolean;
  verify_email?: boolean;
};

const dateTime = (value: number) =>
  new Intl.DateTimeFormat(undefined, {
    dateStyle: "full",
    timeStyle: "short",
  }).format(new Date(value * 1000));

function checkInMessage(info: CheckIn) {
  if (info.can_resume) return "Your assessment is still running. Resume in this browser.";
  if (info.early_setup) return "System checks are open. You can prepare now without starting your timer.";
  if (info.status === "scheduled") return "This check-in hasn’t opened yet.";
  if (info.status === "closed") return "This check-in has closed.";
  if (info.verify_email) return "Confirm your email address to join this training round.";
  if (info.can_start === false) return "Sign in with the email your training team invited.";
  return `Your access is open, ${info.candidate}.`;
}

export function AuthPortal({
  variant,
  googleAvailable = false,
  recoveryAvailable = false,
  returnTo = "/workspace",
}: {
  variant: "sign-in" | "sign-up" | "join";
  googleAvailable?: boolean;
  recoveryAvailable?: boolean;
  returnTo?: string;
}) {
  const signup = variant === "sign-up";
  const join = variant === "join";
  const router = useRouter();
  const [invitation, setInvitation] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [checked, setChecked] = useState<CheckIn>();
  const canEnter = checked && checked.can_start !== false &&
    (checked.status === "open" || checked.early_setup || checked.can_resume);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [googleBusy, setGoogleBusy] = useState(false);
  const [error, setError] = useState("");
  const [awaitingEmail, setAwaitingEmail] = useState("");

  useEffect(() => {
    const params = new URLSearchParams(window.location.hash.slice(1));
    if (variant === "join") {
      const code =
        params.get("code") || sessionStorage.getItem("proofloop-training-code");
      if (code) {
        setInviteCode(code.slice(0, 40));
        if (!params.has("code"))
          history.replaceState(
            null,
            "",
            "/join#code=" + encodeURIComponent(code),
          );
      }
      sessionStorage.removeItem("proofloop-training-code");
    }
    const google = new URLSearchParams(window.location.search).get("google");
    if (variant !== "join") {
      const invite =
        params.get("invite") ??
        (google ? sessionStorage.getItem("proofloop-google-invite") : null);
      if (invite) {
        const token = invite.slice(0, 100);
        setInvitation(token);
        if (!params.has("invite")) {
          history.replaceState(
            null,
            "",
            location.pathname +
              location.search +
              "#invite=" +
              encodeURIComponent(token),
          );
        }
      }
      sessionStorage.removeItem("proofloop-google-invite");
    }
    if (google)
      setError(googleMessages[google] ?? "Google sign-in did not finish.");
    setReady(true);
  }, [variant]);

  function destination() {
    return accountDestination(returnTo);
  }

  async function googleSignIn() {
    setGoogleBusy(true);
    setError("");
    try {
      if (invitation)
        sessionStorage.setItem("proofloop-google-invite", invitation);
      await startGoogle(signup ? "sign-up" : "sign-in", {
        invitation,
        next: destination(),
      });
    } catch (failure) {
      setError((failure as Error).message);
      setGoogleBusy(false);
    }
  }

  async function accountSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const account = await requestWhenReady<Account>(
        signup ? "/account/signup" : "/account/login",
        {
          method: "POST",
          data: {
            email: fields.get("email"),
            password: fields.get("password"),
            invitation,
            ...(signup
              ? {
                  name: fields.get("name"),
                }
              : {}),
          },
        },
      );
      if (account.invitation_pending) {
        setAwaitingEmail(account.email);
        setBusy(false);
        return;
      }
      location.replace(destination());
    } catch (failure) {
      setError((failure as Error).message);
      setBusy(false);
    }
  }

  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const info = await requestWhenReady<CheckIn>("/check-in", {
        method: "POST",
        data: { code: inviteCode },
      });
      setChecked(info);
    } catch (failure) {
      setChecked(undefined);
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function begin() {
    setBusy(true);
    setError("");
    try {
      const result = await requestWhenReady<{
        access: string;
        session: Session;
      }>("/check-in/begin", {
        method: "POST",
        data: { code: inviteCode },
      });
      const credentials: Credentials = {
        id: result.session.id,
        access: result.access,
      };
      const mode = checked?.training ? "account" : "drive";
      sessionStorage.setItem(
        "proofloop-" + mode + "-session",
        JSON.stringify(credentials),
      );
      router.replace(attemptPath(mode, credentials.id));
    } catch (failure) {
      setError((failure as Error).message);
      setBusy(false);
    }
  }

  return (
    <main className={invitation ? "portal-layout portal-invitation" : "portal-layout"}>
      <div className="portal-content">
        <header className="portal-header">
          <Logo />
          <Link href="/" className="portal-back">
            <ArrowLeft size={15} /> Home
          </Link>
        </header>
        <section className="portal-form">
          <PortalBuddy checkIn={join} />
          <div className="portal-icon">
            {join ? <ScanLine size={23} /> : <ShieldCheck size={23} />}
          </div>
          <h1>
            {join
              ? "Candidate check-in"
              : invitation
                ? signup
                  ? "Accept your staff invitation"
                  : "Sign in to accept your invitation"
                : signup
                  ? "Create your candidate account"
                  : "Welcome back"}
          </h1>
          <p>
            {join
              ? "Use the unique code from your assessment invitation."
              : invitation
                ? "Use the email address on your hiring workspace invitation."
                : signup
                  ? "Practice AI-assisted assessments and keep your attempts in one place."
                  : "Sign in to run, review, or take an assessment."}
          </p>
          {join ? (
            <>
              <form method="post" onSubmit={check}>
                <label htmlFor="checkin-code">Access code</label>
                <input
                  id="checkin-code"
                  className="checkin-code"
                  autoCapitalize="characters"
                  autoComplete="off"
                  maxLength={40}
                  placeholder="XXXX-XXXX-XXXX-XXXX"
                  required
                  value={inviteCode}
                  onChange={(event) => {
                    setInviteCode(event.target.value.toUpperCase());
                    setChecked(undefined);
                    setError("");
                  }}
                />
                <ErrorBox error={error} />
                {!canEnter ? (
                  <button
                    className="studio-btn accent portal-submit"
                    disabled={busy || !ready}
                  >
                    {busy ? (
                      <DoodleLoading label="Checking access…" />
                    ) : (
                      <>
                        {checked ? "Check again" : "Check access"}
                        <ArrowRight size={17} />
                      </>
                    )}
                  </button>
                ) : null}
              </form>
              {checked ? (
                <div
                  className={"checkin-status " + checked.status}
                  role="status"
                >
                  <strong>{checked.name}</strong>
                  <p>
                    {checkInMessage(checked)}
                  </p>
                  {canEnter && !checked.can_resume && (
                    <p>{checked.full_duration
                      ? "Start before the window closes to get your full assessment time. You can finish after it closes."
                      : "All work stops at closing time, even if you start late."}
                      {!checked.training && " Use your exam computer. Opening the assessment or system check locks this link to your browser."}</p>
                  )}
                  <dl>
                    {checked.setup_opens && checked.setup_opens < checked.opens && (
                      <><dt>System check</dt><dd>{dateTime(checked.setup_opens)}</dd></>
                    )}
                    <dt>{checked.full_duration ? "Assessment opens" : "Opens"}</dt>
                    <dd>{dateTime(checked.opens)}</dd>
                    <dt>{checked.full_duration ? "Start before" : "Closes"}</dt>
                    <dd>{dateTime(checked.closes)}</dd>
                  </dl>
                  {checked.verify_email && checked.status !== "closed" && (
                    <VerifyEmailNotice>
                      Open the link we emailed you, then check again.
                    </VerifyEmailNotice>
                  )}
                  {checked.training &&
                    checked.can_start === false &&
                    !checked.verify_email &&
                    checked.status !== "closed" && (
                      <div className="training-links">
                        <Link
                          className="studio-btn accent"
                          href="/sign-in?next=%2Fjoin"
                          onClick={() =>
                            sessionStorage.setItem(
                              "proofloop-training-code",
                              inviteCode,
                            )
                          }
                        >
                          {checked.signed_in ? "Switch account" : "Sign in"}{" "}
                          <ArrowRight size={16} />
                        </Link>
                        <Link
                          className="table-link"
                          href="/sign-up?next=%2Fjoin"
                          onClick={() =>
                            sessionStorage.setItem(
                              "proofloop-training-code",
                              inviteCode,
                            )
                          }
                        >
                          Create an account
                        </Link>
                      </div>
                    )}
                  {canEnter && (
                    <button
                      className="studio-btn accent portal-submit"
                      disabled={busy}
                      onClick={() => void begin()}
                    >
                      {busy ? (
                        <DoodleLoading label="Opening assessment…" />
                      ) : (
                        <>
                          {checked.started || checked.can_resume
                            ? "Resume assessment"
                            : checked.setup_opens && checked.setup_opens < checked.opens
                              ? "Open system check"
                              : "Start timed assessment"}
                          <ArrowRight size={17} />
                        </>
                      )}
                    </button>
                  )}
                </div>
              ) : null}
              <p className="portal-switch">
                Want to try ProofLoop?{" "}
                <Link href="/assessments">Open practice</Link>
              </p>
            </>
          ) : (
            <>
              {awaitingEmail ? (
                <>
                  <VerifyEmailNotice>
                    {`We sent a link to ${awaitingEmail}. Open it to confirm your email and finish accepting the invitation.`}
                  </VerifyEmailNotice>
                  <Link className="studio-btn accent portal-submit" href="/workspace">
                    Continue to your workspace <ArrowRight size={17} />
                  </Link>
                </>
              ) : (
              <form method="post" onSubmit={accountSubmit}>
                {signup && (
                  <>
                    <label htmlFor="account-name">Full name</label>
                    <input
                      id="account-name"
                      name="name"
                      autoComplete="name"
                      maxLength={80}
                      required
                    />
                  </>
                )}
                <label htmlFor="account-email">Email address</label>
                <input
                  id="account-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  maxLength={254}
                  required
                />
                <label htmlFor="account-password">Password</label>
                <input
                  id="account-password"
                  name="password"
                  type="password"
                  autoComplete={signup ? "new-password" : "current-password"}
                  minLength={signup ? 12 : undefined}
                  maxLength={128}
                  required
                  aria-describedby={signup ? "password-help" : undefined}
                />
                {signup && (
                  <small id="password-help">Use at least 12 characters.</small>
                )}
                <ErrorBox error={error} />
                <button
                  className="studio-btn accent portal-submit"
                  disabled={busy || !ready}
                >
                  {busy
                    ? "Please wait…"
                    : signup
                      ? invitation
                        ? "Accept invitation"
                        : "Create candidate account"
                      : "Sign in"}
                  <ArrowRight size={17} />
                </button>
              </form>
              )}
              {(busy || googleBusy) && (
                <DoodleLoading
                  label={
                    googleBusy
                      ? "Opening Google sign-in…"
                      : "Opening your workspace…"
                  }
                />
              )}
              {googleAvailable && (
                <div className="portal-google">
                  <GoogleButton
                    disabled={busy || googleBusy || !ready}
                    onClick={() => void googleSignIn()}
                  >
                    {googleBusy ? "Opening Google…" : "Continue with Google"}
                  </GoogleButton>
                </div>
              )}
              {!signup && recoveryAvailable && (
                <Link className="portal-forgot" href="/forgot-password">
                  Forgot your password?
                </Link>
              )}
              <p className="portal-switch">
                {signup ? "Already have an account?" : "New to ProofLoop?"}{" "}
                <Link
                  href={
                    (signup ? "/sign-in" : "/sign-up") +
                    (returnTo === "/workspace"
                      ? ""
                      : "?" + new URLSearchParams({ next: returnTo })) +
                    (invitation
                      ? "#invite=" + encodeURIComponent(invitation)
                      : "")
                  }
                >
                  {signup
                    ? "Sign in"
                    : invitation
                      ? "Accept with a new account"
                      : "Create a candidate account"}
                </Link>
              </p>
              <Link className="portal-candidate-link" href="/join">
                <ScanLine size={16} /> Candidate check-in{" "}
                <ArrowRight size={15} />
              </Link>
            </>
          )}
        </section>
      </div>
      <aside
        className="portal-art"
        aria-label={
          join ? "Timed assessment information" : "ProofLoop workspace features"
        }
      >
        <div className="portal-art-orbit orbit-first" />
        <div className="portal-art-orbit orbit-second" />
        <div className="portal-art-orbit orbit-third" />
        <Image
          className="portal-doodle"
          src="/doodles/portal.webp"
          width={229}
          height={153}
          alt=""
          unoptimized
        />
        <PortalBuddy checkIn={join} />
        <div className="portal-art-text">
          <h2>
            {join
              ? "Your assessment starts here."
              : signup && !invitation
                ? "Practice the way you work."
                : "A clear view of every assessment."}
          </h2>
          <p>
            {join
              ? "Your hiring team sets the check-in window and the challenge is assigned before you start."
              : signup && !invitation
                ? "Prompt the assistant, test the code, and see where your next prompt can do more."
                : "Run or review an assessment and see the prompts, tests, and repairs behind each score."}
          </p>
        </div>
        <div className="portal-art-footer">
          <CodeXml size={16} /> ProofLoop assessment workspace
        </div>
      </aside>
    </main>
  );
}
