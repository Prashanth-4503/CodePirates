import type { Account } from "../components/types";

export const workspaceTabs = {
  admin: [
    "assessments",
    "challenges",
    "training",
    "scorecards",
    "proctoring",
    "drives",
    "team",
    "models",
    "profile",
  ],
  evaluator: ["scorecards", "proctoring", "assessments", "training", "profile"],
  candidate: ["candidate", "profile"],
} as const;

export type WorkspaceTab = (typeof workspaceTabs)[Account["role"]][number];
const tabs = new Set<string>(Object.values(workspaceTabs).flat());

export function isAttemptId(value: string | null | undefined): value is string {
  return typeof value === "string" && /^[a-f0-9]{32}$/.test(value);
}

export function workspaceTab(role: Account["role"], view?: string | null) {
  const allowed: readonly WorkspaceTab[] = workspaceTabs[role];
  return allowed.find((tab) => tab === view) ?? allowed[0];
}

export function workspacePath(view: WorkspaceTab, drive?: string) {
  const query = new URLSearchParams({ view });
  if (view === "scorecards" && isAttemptId(drive)) query.set("drive", drive);
  return "/workspace?" + query.toString();
}

export function attemptPath(mode: "account" | "attempt" | "drive", id: string) {
  return "/practice?" + new URLSearchParams({ [mode]: "1", id }).toString();
}

// Return targets contain only app routes and non-secret record identifiers.
export function accountDestination(value?: string | null) {
  if (value === "/workspace" || value === "/join") return value;
  const invite = /^\/games\?join=([2-9A-HJ-NP-Z]{6})$/.exec(value ?? "");
  if (invite) return "/games?room=" + invite[1];
  if (
    value &&
    /^(?:\/labs(?:\/[a-z0-9]+(?:-[a-z0-9]+)*)?|\/games(?:\?room=[2-9A-HJ-NP-Z]{6})?)$/.test(
      value,
    )
  ) {
    return value;
  }
  const section = /^\/workspace\?view=([a-z]+)(?:&drive=([a-f0-9]{32}))?$/.exec(
    value ?? "",
  );
  if (section && tabs.has(section[1]))
    return workspacePath(section[1] as WorkspaceTab, section[2]);
  const attempt = /^\/practice\?account=1&id=([a-f0-9]{32})$/.exec(value ?? "");
  return attempt ? attemptPath("account", attempt[1]) : "/workspace";
}

export function signInPath(destination: string) {
  return (
    "/sign-in?" +
    new URLSearchParams({ next: accountDestination(destination) }).toString()
  );
}
