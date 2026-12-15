"use client";

import { requestWhenReady } from "./types";

export const googleMessages: Record<string, string> = {
  cancelled: "Google sign-in was cancelled or expired. Try again.",
  unverified:
    "Google couldn’t verify this sign-in. Try again with a verified Google account.",
  existing_account:
    "This email already has an account. Sign in with your existing password. You can connect Google from Profile.",
  signup_required: "Create a ProofLoop account with Google first.",
  bad_invite:
    "Use the Google account with the invited email address. Ask your team for a new link if the invitation has expired.",
  already_linked:
    "This Google account is already connected to a ProofLoop account.",
  link_mismatch:
    "Use the Google account with the same email as your ProofLoop account.",
  verify_required: "Confirm your email address before connecting Google.",
};

export async function startGoogle(
  mode: "sign-in" | "sign-up" | "link" | "operator",
  options?: { invitation?: string; next?: string },
) {
  const result = await requestWhenReady<{ url: string }>(
    "/account/google/start",
    {
      method: "POST",
      data: { mode, ...options },
    },
  );
  const destination = new URL(result.url);
  if (destination.origin !== "https://accounts.google.com") {
    throw new Error("Google sign-in could not start.");
  }
  window.location.assign(destination);
}

export function GoogleButton({
  children,
  disabled,
  onClick,
}: {
  children: string;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      className="studio-btn quiet"
      type="button"
      disabled={disabled}
      onClick={onClick}
    >
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 48 48">
        <path
          fill="#4285F4"
          d="M43.6 24.5c0-1.4-.1-2.7-.4-4H24v7.7h11a9.6 9.6 0 0 1-4.1 6.3v5.2h6.6c3.9-3.6 6.1-8.9 6.1-15.2Z"
        />
        <path
          fill="#34A853"
          d="M24 44c5.5 0 10.2-1.8 13.5-4.9l-6.6-5.2c-1.8 1.2-4.1 2-6.9 2-5.3 0-9.9-3.6-11.5-8.5H5.7v5.3A20.4 20.4 0 0 0 24 44Z"
        />
        <path
          fill="#FBBC05"
          d="M12.5 27.4a12.2 12.2 0 0 1 0-6.8v-5.3H5.7a20.1 20.1 0 0 0 0 17.4l6.8-5.3Z"
        />
        <path
          fill="#EA4335"
          d="M24 12c3 0 5.6 1 7.7 3l5.8-5.7A19.1 19.1 0 0 0 24 4 20.4 20.4 0 0 0 5.7 15.3l6.8 5.3C14.1 15.6 18.7 12 24 12Z"
        />
      </svg>
      {children}
    </button>
  );
}
