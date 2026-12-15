export type TestCase = {
  id: string;
  name: string;
  args: unknown[];
  expected: unknown;
  hidden?: boolean;
  debug?: boolean;
  run_id?: string;
  revision_id?: string;
  weight?: number;
  passed?: boolean;
  actual?: unknown;
  error?: string;
};
export type Criterion = { id: string; label: string; anchors: string[] };
export type Challenge = {
  id: string;
  title: string;
  description: string;
  language: string;
  minutes: number;
  budget: number;
  version: number;
  published: boolean;
  cases: TestCase[];
  hidden_count: number;
  starter: string;
  reference: string;
  regression: string;
  rubric: Criterion[];
};
export type Evidence = {
  id: string;
  label: string;
  points: number;
  maximum: number;
  reason: string;
  evidence: string;
  source: string;
  review: boolean;
  confidence: number | null;
  turn_id?: string;
  stage?: "build" | "debug";
  case_name?: string;
  calibration?: string | null;
  model_check?: "supported" | "abstained" | "disagreed" | null;
  laya_suggested_points?: number | null;
  review_reason?: string | null;
  run_id?: string;
  revision_id?: string;
};
export type Score = {
  version?: number;
  quality: number;
  improvement: number;
  build: number;
  debug: number;
  total: number;
  laya: string;
  rubric: Evidence[];
};
export type Context = {
  full: number;
  compact: number;
  saved: number;
  folded: number;
  estimator?: string;
};
export type Turn = {
  id: string;
  request_id?: string;
  at: number;
  prompt: string;
  message: string;
  code: string;
  model: string;
  revision_id: string;
  usage: { input: number; output: number };
  evidence: TestCase[];
  stage?: "build" | "debug";
};
type ReviewedTurn = Turn & {
  context: Context;
  usage: Turn["usage"] & { cached: number; reasoning?: number };
};
export type Revision = {
  id: string;
  at: number;
  code: string;
  adapter: string;
  source: string;
};
export type SessionEvent = {
  type: string;
  at: number;
  revision_id?: string;
  turn_id?: string;
  run_id?: string;
  client_reported?: boolean;
  observed_at?: number | null;
  incident_id?: string;
  counted?: boolean;
  has_image?: boolean;
  has_clip?: boolean;
  setup_photo?: boolean;
  identity?: boolean;
  reviews?: {decision: "cleared" | "escalated"; reason: string; name: string; at: number}[];
  characters?: number;
  milliseconds?: number;
};
export type ProctorStatus = {
  window_closes?: number | null;
  start_opens?: number;
  start_closes?: number;
  server_now?: number;
  minutes?: number;
  state: "setup" | "active" | "paused" | "disqualified";
  exits: number;
  flags: number;
  /** Warnings allowed; the next counted violation ends the attempt. */
  flag_limit: number;
  warnings_left?: number;
  identity?: "verified" | "review" | "approved" | "rejected" | null;
  /** Seconds between live screen images; 0 when live viewing is off. */
  live_frame_seconds?: number;
  identity_required?: boolean;
  reason?: string | null;
  retention_days: number;
  last_incident?: { id: string; kind: string; label: string; counted: boolean; warning?: number | null; at?: number } | null;
};
export type Counts = { passed: number; total: number };
export type Run = {
  id: string;
  at: number;
  stage: string;
  label: string;
  cases: TestCase[];
  counts: Counts;
  revision_id: string;
};
export type TokenMetrics = {
  input: number;
  output: number;
  total: number;
  cache_hits: number;
  estimated_saved: number;
  estimated_full_history_total: number;
  debug_prompts: number;
};
export type ReportSource = "individual" | "cohort" | "placement" | "practice" | "synthetic";
export type Summary = {
  candidate_email?: string;
  candidate_department?: string;
  candidate_external_id?: string;
  model?: string;
  run_count?: number;
  revision_count?: number;
  build_counts?: Counts;
  debug_counts?: Counts;
  id: string;
  candidate: string;
  challenge: Challenge;
  stage: string;
  deadline: number;
  started: number;
  synthetic: boolean;
  practice?: boolean;
  score: Score;
  used: number;
  saved: number;
  turn_count: number;
  token_metrics?: TokenMetrics;
  ended_at?: number | null;
  completion_reason?: "time_limit" | "submitted" | "not_started" | "integrity_limit" | null;
  proctor?: ProctorStatus;
  decision?: {action: "clear" | "reject" | "retest"; reason?: string; name?: string; at?: number; replacement?: string};
  appeal?: {state: "open" | "upheld" | "overturned"; at: number; reason?: string};
  appeal_state?: "open" | "upheld" | "overturned";
  retest_of?: string;
  phone_review?: boolean;
  pending_reviews?: number;
  review_required?: boolean;
  escalations?: number;
  finalizing?: boolean;
  evaluation_error?: string | null;
  report?: {
    source: ReportSource;
    group_id?: string;
    group_name?: string;
    round_name?: string;
  };
};
export type Session = Omit<Summary, "saved" | "token_metrics"> & {
  code: string;
  adapter: string;
  can_use_ai: boolean;
  model: string;
  busy: boolean;
  server_now?: number;
  session_revision?: number;
  submission?: {
    id: string;
    state: "working" | "done" | "failed";
    waiting?: boolean;
    error?: string;
  };
  turns: Turn[];
  revisions: Revision[];
  published_runs: Run[];
  events: SessionEvent[];
  checkpoints: { build?: string; debug?: string };
  build_counts: Counts;
  debug_counts: Counts;
  build_results?: TestCase[];
  debug_results?: TestCase[];
  note?: string;
};
export type ReviewedSession = Omit<Session, "turns"> &
  Pick<Summary, "saved" | "token_metrics"> & { turns: ReviewedTurn[] };
export type Credentials = { id: string; access: string };
export type AvatarId =
  | "round-glasses"
  | "beanie"
  | "curly"
  | "headphones"
  | "fringe"
  | "ponytail"
  | "wavy"
  | "star-glasses";
export type Account = {
  operator_available?: boolean;
  id: string;
  name: string;
  email: string;
  role: "admin" | "evaluator" | "candidate";
  workspace_id: string;
  workspace: string;
  avatar?: AvatarId | null;
  demo?: boolean;
  google_available?: boolean;
  google_connected?: boolean;
  email_mode?: "disabled" | "test" | "live";
  email_verified?: boolean;
  invitation_pending?: boolean;
};
export const roleLabel = {
  admin: "Administrator",
  evaluator: "Evaluator",
  candidate: "Candidate",
} as const;
export type Estimate = {
  context: Pick<Context, "compact">;
  hint: string;
  guardrail?: string;
  budget?: {
    can_send: boolean;
  };
};

export const format = (value: number) =>
  value.toLocaleString("en-US", { maximumFractionDigits: 2 });
export const time = (value: number) =>
  new Date(value * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
export const json = (value: unknown) =>
  value === undefined ? "—" : JSON.stringify(value);
export const stageName = (stage: string) =>
  ({
    build: "Build phase",
    debug: "Debug phase",
    complete: "Completed",
    expired: "Timed out",
    setup: "System check",
    disqualified: "Disqualified",
  })[stage] ?? stage;
export const languageName = (language: string) =>
  language === "javascript" ? "JavaScript" : "Python";

export class RequestError extends Error {
  constructor(
    message: string,
    readonly retryAfter: number,
    readonly status?: number,
  ) {
    super(message);
  }
}

function retrySeconds(response: Response) {
  const value = response.headers.get("Retry-After");
  if (!value) return 0;
  const seconds = /^\d+$/.test(value)
    ? Number(value)
    : Math.ceil((Date.parse(value) - Date.now()) / 1000);
  // Avoid overflowing the browser timer and accidentally retrying immediately.
  return seconds > 0 && seconds < 2_147_482 ? seconds : 0;
}

function waitForRetry(seconds: number, signal?: AbortSignal) {
  signal?.throwIfAborted();
  return new Promise<void>((resolve, reject) => {
    // Spread simultaneous retries without undercutting the server's minimum.
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, seconds * 1000 + Math.floor(Math.random() * 1000));
    function abort() {
      clearTimeout(timer);
      reject(signal?.reason);
    }
    signal?.addEventListener("abort", abort, { once: true });
  });
}

export async function request<T>(
  path: string,
  options?: {
    method?: string;
    data?: unknown;
    access?: string;
    workspace?: string;
    groq?: string;
    race?: string;
    signal?: AbortSignal;
    proctor?: string;
    keepalive?: boolean;
  },
) {
  const headers = new Headers();
  if (options?.access) headers.set("X-Session-Key", options.access);
  if (options?.proctor) headers.set("X-ProofLoop-Proctor", options.proctor);
  if (options?.workspace) headers.set("X-Workspace-Key", options.workspace);
  if (options?.groq) headers.set("X-Groq-Key", options.groq);
  if (options?.race) headers.set("X-Race-Token", options.race);
  const multipart = options?.data instanceof FormData;
  if (options?.data !== undefined && !multipart)
    headers.set("Content-Type", "application/json");
  const init: RequestInit = {
    method: options?.method,
    headers,
    signal: options?.signal,
    keepalive: options?.keepalive,
    body:
      options?.data === undefined
        ? undefined
        : multipart
          ? (options.data as FormData)
          : JSON.stringify(options.data),
    cache: "no-store",
  };
  const url = "/api/v1" + path;
  options?.signal?.throwIfAborted();
  let response = await fetch(url, init);
  if (response.status === 503 && response.headers.get("X-ProofLoop-Starting") === "1") {
    await response.body?.cancel().catch(() => {});
    await waitForRetry(retrySeconds(response) || 2, options?.signal);
    options?.signal?.throwIfAborted();
    response = await fetch(url, init);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = body.detail;
    throw new RequestError(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((item) => item.msg).join(". ")
          : "The request could not be completed.",
      (response.status === 503 && !response.headers.has("X-ProofLoop-Starting")) || response.status === 429
        ? retrySeconds(response)
        : 0,
      response.status,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export async function requestWhenReady<T>(
  path: string,
  options?: Parameters<typeof request>[1] & { retryUntil?: number; onCapacityWait?: () => void; latestPass?: () => string },
) {
  // Only these candidate writes are deduplicated by the API. A generic 503
  // can arrive after a write ran, unlike the proxy's explicit startup signal.
  const method = options?.method?.toUpperCase() ?? "GET";
  const data = options?.data;
  const canRetry = method === "GET" || method === "HEAD" || (
    method === "POST" &&
    /^\/sessions\/[^/?]+\/(prompt|submit|run)(?:\?|$)/.test(path) &&
    data !== null && typeof data === "object" && "request_id" in data &&
    typeof data.request_id === "string" && data.request_id.trim() !== ""
  );
  for (let attempt = 0; ; attempt++) {
    try {
      return await request<T>(path, options?.latestPass ? { ...options, proctor: options.latestPass() } : options);
    } catch (error) {
      if (!canRetry || !(error instanceof RequestError) || !error.retryAfter) throw error;
      const capacityWait = method === "POST" && path.endsWith("/prompt") &&
        error.status === 429 && error.retryAfter <= 5 && attempt < 3;
      if (!capacityWait && (error.status !== 503 || attempt >= 8)) throw error;
      if (options?.retryUntil !== undefined &&
          performance.now() + (error.retryAfter + 1) * 1000 >= options.retryUntil) throw error;
      if (capacityWait || path.endsWith("/run")) options?.onCapacityWait?.();
      await waitForRetry(error.retryAfter, options?.signal);
    }
  }
}
