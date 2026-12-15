"use client";

import Image from "next/image";
import { Check, Save } from "lucide-react";
import { useState, type FormEvent } from "react";
import { ErrorBox } from "./ui";
import { VerifyEmailNotice } from "./email-verification";
import { GoogleButton, googleMessages, startGoogle } from "./google-sign-in";
import { request, roleLabel, type Account, type AvatarId } from "./types";

const portraits = [
  ["round-glasses", "Round glasses"],
  ["beanie", "Beanie"],
  ["curly", "Curly hair"],
  ["headphones", "Headphones"],
  ["fringe", "Fringe"],
  ["ponytail", "Ponytail"],
  ["wavy", "Wavy hair"],
  ["star-glasses", "Star glasses"],
] as const;

export function AccountAvatar({
  name,
  avatar,
  className = "",
}: {
  name: string;
  avatar?: AvatarId | null;
  className?: string;
}) {
  const initials = name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => Array.from(part)[0] ?? "")
    .join("")
    .toLocaleUpperCase();
  const portrait = portraits.find(([id]) => id === avatar);
  return (
    <span className={"account-avatar " + className} aria-hidden="true">
      {portrait ? (
        <Image
          src={"/avatars/" + portrait[0] + ".webp"}
          alt=""
          width={96}
          height={96}
          unoptimized
        />
      ) : (
        initials
      )}
    </span>
  );
}

export function AccountProfile({
  account,
  onSave,
}: {
  account: Account;
  onSave: (account: Account) => void;
}) {
  const [selected, setSelected] = useState<AvatarId | null>(
    account.avatar ?? null,
  );
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [connecting, setConnecting] = useState(false);
  const [connectionError, setConnectionError] = useState(() => {
    if (typeof window === "undefined") return "";
    const code = new URLSearchParams(window.location.search).get("google");
    return code ? (googleMessages[code] ?? "") : "";
  });
  const role = roleLabel[account.role];

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (selected === (account.avatar ?? null) || saving) return;
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      const updated = await request<Account>("/account/avatar", {
        method: "PUT",
        data: { avatar: selected },
      });
      onSave(updated);
      setSaved(true);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setSaving(false);
    }
  }

  function choose(avatar: AvatarId | null) {
    setSelected(avatar);
    setSaved(false);
    setError("");
  }

  async function connectGoogle() {
    setConnecting(true);
    setConnectionError("");
    try {
      await startGoogle("link");
    } catch (failure) {
      setConnectionError((failure as Error).message);
      setConnecting(false);
    }
  }

  return (
    <>
      <header className="dash-heading">
        <div>
          <h1>Your profile</h1>
          <p>Choose the face that shows up beside your name.</p>
        </div>
      </header>
      <div className="profile-grid">
        <section
          className="dash-card profile-card"
          aria-labelledby="account-details"
        >
          <div className="profile-cover">
            <Image
              src="/doodles/portal.webp"
              width={145}
              height={97}
              alt=""
              unoptimized
            />
            <AccountAvatar
              name={account.name}
              avatar={selected}
              className="profile-preview-avatar"
            />
          </div>
          <div className="profile-details">
            <h2 id="account-details">{account.name}</h2>
            <p>{role}</p>
            <dl>
              <div>
                <dt>Email</dt>
                <dd>{account.email}</dd>
              </div>
              <div>
                <dt>Workspace</dt>
                <dd>{account.workspace}</dd>
              </div>
            </dl>
            {account.email_verified === false && (
              <VerifyEmailNotice>
                Confirm your email to join training rounds, accept team
                invitations, and connect Google.
              </VerifyEmailNotice>
            )}
            {!account.demo &&
              (account.google_available || account.google_connected) && (
                <div className="profile-google">
                  {account.google_connected ? (
                    <p>
                      <Check size={16} aria-hidden="true" /> Google sign-in
                      connected
                    </p>
                  ) : account.email_verified === false ? null : (
                    <GoogleButton
                      disabled={connecting}
                      onClick={() => void connectGoogle()}
                    >
                      {connecting ? "Opening Google…" : "Connect Google"}
                    </GoogleButton>
                  )}
                  <ErrorBox error={connectionError} />
                </div>
              )}
          </div>
        </section>
        <form className="dash-card profile-form" onSubmit={save}>
          <fieldset disabled={saving}>
            <legend>Choose an avatar</legend>
            <div className="avatar-choices">
              <label className="avatar-choice">
                <input
                  type="radio"
                  name="avatar"
                  value=""
                  checked={selected === null}
                  onChange={() => choose(null)}
                />
                <AccountAvatar name={account.name} />
                <span>Initials</span>
              </label>
              {portraits.map(([id, label]) => (
                <label className="avatar-choice" key={id}>
                  <input
                    type="radio"
                    name="avatar"
                    value={id}
                    checked={selected === id}
                    onChange={() => choose(id)}
                  />
                  <AccountAvatar name={account.name} avatar={id} />
                  <span>{label}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <ErrorBox error={error} />
          <div className="profile-actions">
            <button
              className="studio-btn accent"
              disabled={saving || selected === (account.avatar ?? null)}
            >
              <Save size={16} /> {saving ? "Saving…" : "Save avatar"}
            </button>
            <span role="status">
              {saved && (
                <>
                  <Check size={15} /> Avatar saved
                </>
              )}
            </span>
          </div>
        </form>
      </div>
    </>
  );
}
