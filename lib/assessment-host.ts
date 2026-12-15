import { APIError, Sandbox } from "@vercel/sandbox";
import { createHmac } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";

const port = 8765;
// Preview and development deployments get their own sandboxes. Sharing production's name let
// any branch push stop the production API, mid-exam, to boot its own commit.
const environmentSuffix =
  process.env.VERCEL_ENV && process.env.VERCEL_ENV !== "production" ? "-" + process.env.VERCEL_ENV : "";
const assessmentName = "proofloop-assessment-api" + environmentSuffix;
const raceName = "proofloop-prompt-circuit" + environmentSuffix;
const raceRegion = "bom1";
const repository = "https://github.com/WLiam18/CodePirates.git";

const bootCommand =
  "set -euo pipefail; " +
  "root=/vercel/sandbox/proofloop; " +
  'if [ ! -d "$root/.git" ]; then git init -q "$root"; git -C "$root" remote add origin "$PROOFLOOP_REPOSITORY"; fi; ' +
  'if [ "$(git -C "$root" rev-parse --verify HEAD 2>/dev/null || true)" != "$PROOFLOOP_COMMIT" ]; then ' +
  'git -C "$root" fetch --quiet --depth 1 origin "$PROOFLOOP_COMMIT"; git -C "$root" checkout --quiet --detach FETCH_HEAD; fi; ' +
  'cd "$root"; exec bash "$PROOFLOOP_START_SCRIPT"';

type Host = { baseUrl: string; token?: string; region?: string; expiresAt?: number; sandbox?: boolean };
type HostCache = {
  starting?: Promise<Host & { ready: boolean }>;
  cached?: Host;
  checkedAt?: number;
};
const assessment: HostCache = {};
const circuit: HostCache = {};
let nextRaceProbe = 0;

export class AssessmentStarting extends Error {}

async function health(baseUrl: string, token: string) {
  try {
    const response = await fetch(baseUrl + "/health", {
      headers: { "X-ProofLoop-Proxy": token },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(2800),
    });
    if (response.ok) return await response.json();
    await response.body?.cancel();
  } catch {
    // An instance that is resuming can take a few seconds to accept traffic.
  }
}

// These only choose and address the sandbox from this server, and a change to
// the race release must not restart the assessment API.
const hostOnlySettings = new Set([
  "PROOFLOOP_VERCEL_SANDBOX",
  "PROOFLOOP_SOURCE_SHA",
  "PROOFLOOP_RACE_SOURCE_SHA",
]);

function forwardedSettings(races: boolean) {
  const settings: Record<string, string> = {};
  for (const [name, value] of Object.entries(process.env)) {
    if (!name.startsWith("PROOFLOOP_") || value == null || hostOnlySettings.has(name)) continue;
    // The race service never received the assessment API's credentials.
    if (races && /SECRET|TOKEN|KEY|PASSWORD|INVITATION/.test(name)) continue;
    settings[name] = value;
  }
  return settings;
}

async function ensureSandbox(commit: string, token: string, races: boolean) {
  const settings = forwardedSettings(races);
  // A running API only reads its environment at boot, and the sandbox restarts
  // only when /health reports another release. Keyed by the proxy token so the
  // identity never reveals a setting, even a short secret.
  const digest = createHmac("sha256", token)
    .update(JSON.stringify(Object.entries(settings).sort(([a], [b]) => (a < b ? -1 : 1))))
    .digest("hex")
    .slice(0, 12);
  const release = commit + "-" + digest;
  const options = {
    name: races ? raceName : assessmentName,
    ...(races ? { region: raceRegion } : {}),
    persistent: !races,
    ports: [port],
    resources: { vcpus: races ? 1 : 2 },
    timeout: (races ? 15 : 40) * 60 * 1000,
  };
  async function openSandbox() {
    if (!races) return Sandbox.getOrCreate(options);
    const regionalOptions = { ...options, resume: true };
    try {
      return await Sandbox.getOrCreate(regionalOptions);
    } catch (error) {
      // Some regions report a missing snapshot as 400 instead of the 410 the SDK handles.
      if (!(error instanceof APIError) || error.json?.error?.code !== "snapshot_not_found") throw error;
      try {
        const stopped = await Sandbox.get({ name: raceName, resume: false });
        if (stopped.status === "stopped" && !stopped.persistent) await stopped.delete();
      } catch (cleanupError) {
        if (!(cleanupError instanceof APIError) || cleanupError.response.status !== 404) throw cleanupError;
      }
      return Sandbox.getOrCreate(regionalOptions);
    }
  }

  let sandbox = await openSandbox();
  let baseUrl = sandbox.domain(port);
  let current = await health(baseUrl, token);
  if (current?.release && current.release !== release) {
    await sandbox.stop();
    sandbox = await openSandbox();
    baseUrl = sandbox.domain(port);
  }
  if (current?.release !== release) {
    await sandbox.runCommand({
      cmd: "flock",
      args: ["-n", "/tmp/proofloop-api.lock", "bash", "-c", bootCommand],
      env: {
        ...settings,
        PROOFLOOP_REPOSITORY: repository,
        PROOFLOOP_COMMIT: commit,
        PROOFLOOP_RELEASE: release,
        PROOFLOOP_PROXY_TOKEN: token,
        PROOFLOOP_RUNTIME_REGION: sandbox.region,
        PROOFLOOP_START_SCRIPT: races
          ? "scripts/vercel-sandbox-races.sh"
          : "scripts/vercel-sandbox-api.sh",
        DATABASE_URL: process.env.DATABASE_URL || "",
        PROOFLOOP_DATABASE_FALLBACKS:
          process.env.PROOFLOOP_DATABASE_FALLBACKS || "",
        ...(races
          ? {}
          : {
              PROOFLOOP_RUNNER_URL:
                "https://" +
                (process.env.VERCEL_PROJECT_PRODUCTION_URL ||
                  "proofloop-assessments.vercel.app") +
                "/api/runner",
              ADMIN_ACCESS_KEY: process.env.ADMIN_ACCESS_KEY || "",
              EVALUATOR_ACCESS_KEY: process.env.EVALUATOR_ACCESS_KEY || "",
              PROOFLOOP_AI_KEY_SECRET: process.env.PROOFLOOP_AI_KEY_SECRET || "",
              REDIS_URL: process.env.REDIS_URL || "",
              PROOFLOOP_CACHE_SECRET: process.env.PROOFLOOP_CACHE_SECRET || "",
              GROQ_API_KEY: process.env.GROQ_API_KEY || "",
              PROOFLOOP_IMPORT_SQLITE:
                process.env.PROOFLOOP_IMPORT_SQLITE || "",
              PROOFLOOP_APP_ORIGIN:
                process.env.PROOFLOOP_APP_ORIGIN ||
                "https://proofloop-assessments.vercel.app",
              PROOFLOOP_CRON_SECRET: process.env.PROOFLOOP_CRON_SECRET || "",
              PROOFLOOP_SUPABASE_SCHEDULER:
                process.env.PROOFLOOP_SUPABASE_SCHEDULER || "",
              GOOGLE_CLIENT_ID: process.env.GOOGLE_CLIENT_ID || "",
              GOOGLE_CLIENT_SECRET: process.env.GOOGLE_CLIENT_SECRET || "",
              PROOFLOOP_INITIAL_ADMIN_INVITATION:
                process.env.PROOFLOOP_INITIAL_ADMIN_INVITATION || "",
              PROOFLOOP_OPERATOR_ACCOUNT_ID:
                process.env.PROOFLOOP_OPERATOR_ACCOUNT_ID || "",
              BREVO_API_KEY: process.env.BREVO_API_KEY || "",
              BREVO_FROM: process.env.BREVO_FROM || "",
              RESEND_API_KEY: process.env.RESEND_API_KEY || "",
              RESEND_FROM: process.env.RESEND_FROM || "",
              RESEND_TEST_RECIPIENT: process.env.RESEND_TEST_RECIPIENT || "",
              PROOFLOOP_EMAIL_TIMEZONE:
                process.env.PROOFLOOP_EMAIL_TIMEZONE || "Asia/Kolkata",
            }),
      },
      detached: true,
    });
    if (!races) {
      const deadline = Date.now() + 115_000;
      do {
        await delay(650);
        current = await health(baseUrl, token);
      } while (current?.release !== release && Date.now() < deadline);
      if (current?.release !== release) throw new AssessmentStarting();
    }
  }
  return {
    baseUrl,
    token,
    sandbox: true,
    region: races ? sandbox.region : undefined,
    expiresAt: sandbox.expiresAt?.getTime(),
    ready:
      current?.release === release &&
      (!races || current?.database === "postgres"),
  };
}

function clearAssessmentHost(host: Host) {
  if (host === assessment.cached) assessment.cached = undefined;
  if (host === circuit.cached) circuit.cached = undefined;
}

function cachedHost(cache: HostCache) {
  const now = Date.now();
  if (
    (cache.cached?.expiresAt != null && cache.cached.expiresAt <= now) ||
    (cache === assessment && now - (cache.checkedAt ?? 0) >= 45_000)
  ) {
    cache.cached = undefined;
  }
  return cache.cached;
}

function openHost(
  cache: HostCache,
  release: string,
  token: string,
  races: boolean,
) {
  cache.starting ??= ensureSandbox(release, token, races).finally(() => {
    cache.starting = undefined;
  });
  return cache.starting;
}

async function assessmentHost(races = false): Promise<Host> {
  if (process.env.ASSESSMENT_API_URL) {
    return { baseUrl: process.env.ASSESSMENT_API_URL, token: process.env.PROOFLOOP_PROXY_TOKEN };
  }

  if (process.env.PROOFLOOP_VERCEL_SANDBOX !== "1") {
    return { baseUrl: "http://127.0.0.1:8765" };
  }

  const release =
    process.env.PROOFLOOP_SOURCE_SHA || process.env.VERCEL_GIT_COMMIT_SHA;
  const token = process.env.PROOFLOOP_PROXY_TOKEN;
  if (!release || !/^[a-f0-9]{40}$/.test(release) || !token) {
    throw new Error("Missing a backend release or proxy credential");
  }
  const circuitRelease = process.env.PROOFLOOP_RACE_SOURCE_SHA;
  if (races && circuitRelease && /^[a-f0-9]{40}$/.test(circuitRelease)) {
    const regional = cachedHost(circuit);
    if (regional) return regional;
    if (circuit.starting || Date.now() >= nextRaceProbe) {
      nextRaceProbe = Date.now() + 8000;
      try {
        const host = await openHost(circuit, circuitRelease, token, true);
        if (host.ready) return (circuit.cached = host);
      } catch (error) {
        console.warn(
          "Regional race service is warming up",
          error instanceof Error ? error.name : "unknown",
        );
      }
    }
  }

  const cached = cachedHost(assessment);
  if (cached) return cached;
  const host = await openHost(
    assessment,
    release,
    token,
    false,
  );
  assessment.checkedAt = Date.now();
  return (assessment.cached = host);
}

export async function assessmentFetch(
  path: string,
  init: RequestInit,
  { races = false, retryRead = false, requestTimeout = 0 } = {},
) {
  for (let attempt = 0; ; attempt++) {
    init.signal?.throwIfAborted();
    const host = await assessmentHost(races);
    init.signal?.throwIfAborted();
    const headers = new Headers(init.headers);
    if (host.token) headers.set("X-ProofLoop-Proxy", host.token);
    let response: Response;
    try {
      response = await fetch(new URL(path, host.baseUrl.replace(/\/$/, "") + "/"), {
        ...init,
        headers,
        signal: requestTimeout ? AbortSignal.timeout(requestTimeout) : init.signal,
      });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      clearAssessmentHost(host);
      if (host.sandbox && retryRead && attempt === 0) continue;
      throw error;
    }
    if (
      !host.sandbox ||
      response.headers.has("x-proofloop-api") ||
      ![410, 502, 503, 504].includes(response.status)
    ) {
      return { response, host };
    }
    clearAssessmentHost(host);
    await response.body?.cancel().catch(() => {});
    // A stopped sandbox cannot have received the request. Other upstream
    // errors may have happened after a write ran, so only repeat safe reads.
    if (attempt === 0 && (retryRead || response.status === 410)) continue;
    if (response.status === 410) throw new AssessmentStarting();
    throw new Error("Assessment upstream interrupted");
  }
}
