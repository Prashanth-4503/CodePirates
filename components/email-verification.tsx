"use client";

import Link from "next/link";
import { ArrowLeft, ArrowRight, MailCheck } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Logo } from "./identity";
import { DoodleLoading } from "./doodle-loading";
import { requestWhenReady } from "./types";
import { ErrorBox } from "./ui";

export function VerifyEmailNotice({ children }: { children: string }) {
  const [state, setState] = useState<"idle" | "busy" | "sent">("idle");
  const [error, setError] = useState("");

  async function resend() {
    setState("busy");
    setError("");
    try {
      await requestWhenReady("/account/verify/resend", { method: "POST" });
      setState("sent");
    } catch (failure) {
      setError((failure as Error).message);
      setState("idle");
    }
  }

  return (
    <div className="verify-notice" role="status">
      <MailCheck size={16} aria-hidden="true" />
      <p>
        {children}{" "}
        {state === "sent" ? (
          "We sent a new link."
        ) : (
          <button
            type="button"
            disabled={state === "busy"}
            onClick={() => void resend()}
          >
            {state === "busy" ? "Sending…" : "Resend the link"}
          </button>
        )}
      </p>
      <ErrorBox error={error} />
    </div>
  );
}

export function EmailVerification() {
  const [error, setError] = useState("");
  const [invitationLost, setInvitationLost] = useState(false);
  const started = useRef(false);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const value = new URLSearchParams(window.location.hash.slice(1)).get(
      "token",
    );
    // Drop the token from history and the address bar before it is spent.
    history.replaceState(null, "", location.pathname);
    if (value?.length !== 43) {
      setError("This verification link is incomplete.");
      return;
    }
    setToken(value);
  }, []);

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token || busy) return;
    const password = new FormData(event.currentTarget).get("password");
    setBusy(true);
    setError("");
    try {
      const result = await requestWhenReady<{ invitation_accepted: boolean | null }>(
        "/account/verify",
        { method: "POST", data: { token, password } },
      );
      if (result.invitation_accepted === false) {
        setToken("");
        setInvitationLost(true);
      } else {
        location.replace("/workspace");
      }
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="public-site recovery-page">
      <header className="studio-width recovery-header">
        <Logo />
        <Link href="/sign-in" className="portal-back">
          <ArrowLeft size={15} /> Sign in
        </Link>
      </header>
      <section className="portal-form recovery-form">
        <div className="portal-icon">
          <MailCheck size={23} aria-hidden="true" />
        </div>
        <h1>Confirm your email</h1>
        {token ? (
          <form onSubmit={confirm}>
            <p>Set the password you’ll use to sign in after confirming your email.</p>
            <label>
              New password
              <input name="password" type="password" autoComplete="new-password"
                minLength={12} maxLength={128} required />
            </label>
            <ErrorBox error={error} />
            <button className="studio-btn accent portal-submit" disabled={busy}>
              {busy ? "Confirming…" : "Set password and confirm"}
            </button>
          </form>
        ) : error ? (
          <>
            <ErrorBox error={error} />
            <p>
              Sign in and use <strong>Resend the link</strong> from your
              profile to get a new one.
            </p>
          </>
        ) : invitationLost ? (
          <>
            <p role="status">
              Your email is confirmed, but the staff invitation has expired or
              was already used. Ask your team for a new link.
            </p>
            <Link className="studio-btn accent portal-submit" href="/workspace">
              Open your workspace <ArrowRight size={17} aria-hidden="true" />
            </Link>
          </>
        ) : (
          <DoodleLoading label="Confirming your email…" />
        )}
      </section>
    </main>
  );
}
