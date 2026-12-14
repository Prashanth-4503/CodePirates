import { ArrowRight, TriangleAlert, Activity, Building2, CheckCircle2, Clock3, Database, Mail, UsersRound } from "lucide-react";
import { useState } from "react";

export type Client = {
  id: string;
  name: string;
  organization: string;
  has_admin: boolean;
  invite_expires: number | null;
  administrators: number;
  evaluators: number;
  cohorts: number;
  placements: number;
};

type AssessmentDay = { date: string; started: number; completed: number };
const roles = [
  ["candidate", "Candidates"],
  ["evaluator", "Evaluators"],
  ["admin", "Workspace administrators"],
] as const;

export type Dashboard = {
  clients: Client[];
  users: Record<(typeof roles)[number][0], { accounts: number; google_linked: number }>;
  assessments: AssessmentDay[];
  generated_at: number;
  database: "postgres" | "sqlite";
  services?: {
    redis: "ready" | "off" | "bypassed";
    laya: "idle" | "starting" | "ready" | "stopped" | "recovering";
    rubric_jobs: number;
    submissions: number;
  };
  mail_mode: "live" | "test" | "disabled";
  mail: { pending: number; sent: number; failed: number; skipped: number };
  audit: { action: string; workspace: string; occurred: number }[];
};

export function clientStatus(client: Client) {
  if (client.has_admin) return "Active";
  return client.invite_expires ? "Invitation pending" : "Needs invitation";
}

const formatDate = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
const formatEvent = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata",
});
const number = new Intl.NumberFormat("en-IN");

function totals(dashboard: Dashboard) {
  return Object.values(dashboard.users).reduce(
    (sum, row) => ({ accounts: sum.accounts + row.accounts, google: sum.google + row.google_linked }),
    { accounts: 0, google: 0 },
  );
}

function AssessmentChart({ days, range, setRange }: { days: AssessmentDay[]; range: number; setRange: (days: number) => void }) {
  const visible = days.slice(-range);
  const maximum = Math.max(1, ...visible.map((day) => day.started));
  const step = Math.max(1, Math.ceil(maximum / 4));
  const scale = step * 4;
  const hasStarts = visible.some((day) => day.started > 0);
  return (
    <section className="ops-card ops-chart" aria-labelledby="ops-chart-title">
      <div className="ops-card-heading">
        <div>
          <h2 id="ops-chart-title">Assessment activity</h2>
          <p>Starts and completions by start date · IST</p>
        </div>
        <div className="ops-range" role="group" aria-label="Assessment date range">
          {[7, 14].map((days) => (
            <button key={days} type="button" aria-pressed={range === days} onClick={() => setRange(days)}>
              {days} days
            </button>
          ))}
        </div>
      </div>
      <div className="ops-legend" aria-hidden="true"><span>Started</span><span>Completed</span></div>
      {hasStarts ? (
        <>
          <div className="ops-plot" aria-hidden="true">
            <div className="ops-plot-axis">
              {[4, 3, 2, 1, 0].map((tick) => <span key={tick}>{number.format(tick * step)}</span>)}
            </div>
            <div className="ops-plot-columns" style={{ gridTemplateColumns: `repeat(${range}, minmax(0, 1fr))` }}>
              {visible.map((day, index) => {
                const date = formatDate.format(new Date(day.date + "T00:00:00Z"));
                return (
                  <div className="ops-plot-day" key={day.date} title={`${date} · ${day.started} started · ${day.completed} completed`}>
                    <div className="ops-bars">
                      <span style={{ height: `${day.started * 100 / scale}%` }} />
                      <span style={{ height: `${day.completed * 100 / scale}%` }} />
                    </div>
                    <span className="ops-plot-date">{range === 7 || index % 2 === 0 ? date : ""}</span>
                  </div>
                );
              })}
            </div>
          </div>
          <details className="ops-chart-data">
            <summary>View daily counts</summary>
            <table className="dash-table">
              <thead><tr><th>Date (IST)</th><th>Started</th><th>Completed</th></tr></thead>
              <tbody>{visible.map((day) => (
                <tr key={day.date}>
                  <td>{formatDate.format(new Date(day.date + "T00:00:00Z"))}</td>
                  <td>{number.format(day.started)}</td>
                  <td>{number.format(day.completed)}</td>
                </tr>
              ))}</tbody>
            </table>
          </details>
        </>
      ) : (
        <div className="ops-empty ops-chart-empty"><Activity size={24} /><p>No assessments started in the last {range} days.</p></div>
      )}
    </section>
  );
}

export function OperationsOverview({ dashboard, openWorkspaces }: { dashboard: Dashboard; openWorkspaces: (status?: ReturnType<typeof clientStatus>) => void }) {
  const [range, setRange] = useState(14);
  const counts = totals(dashboard);
  const active = dashboard.clients.filter((client) => client.has_admin).length;
  const invited = dashboard.clients.filter((client) => !client.has_admin && client.invite_expires).length;
  const workspaceStatus = [
    { label: "Active", value: active, tone: "active" },
    { label: "Invitation pending", value: invited, tone: "invited" },
    { label: "Needs invitation", value: dashboard.clients.length - active - invited, tone: "waiting" },
  ] as const;
  const missing = dashboard.clients.length - active - invited;
  const redisDown = dashboard.services?.redis === "bypassed";
  const layaDown = dashboard.services?.laya === "recovering" || dashboard.services?.laya === "stopped";
  const mailIssue = dashboard.mail.failed > 0 || dashboard.mail_mode !== "live";
  const assessmentCounts = dashboard.assessments.slice(-range).reduce(
    (sum, day) => ({ started: sum.started + day.started, completed: sum.completed + day.completed }),
    { started: 0, completed: 0 },
  );
  const metrics = [
    { label: "Client workspaces", value: dashboard.clients.length, detail: `${number.format(active)} with administrators`, icon: Building2 },
    { label: "User accounts", value: counts.accounts, detail: `${number.format(counts.google)} linked to Google`, icon: UsersRound },
    { label: "Assessments started", value: assessmentCounts.started, detail: `Last ${range} days`, icon: Activity },
    { label: "Assessments completed", value: assessmentCounts.completed, detail: assessmentCounts.started ? `${Math.round(assessmentCounts.completed * 100 / assessmentCounts.started)}% of starts · ${range} days` : "No starts in this period", icon: CheckCircle2 },
  ];
  return (
    <div className="ops-overview">
      {(missing > 0 || mailIssue || redisDown || layaDown) && (
        <section className="ops-attention" aria-labelledby="ops-attention-title">
          <h2 id="ops-attention-title"><TriangleAlert aria-hidden="true" size={17}/> Needs attention</h2>
          <div>
            {missing > 0 && <button type="button" onClick={() => openWorkspaces("Needs invitation")}>
              {missing} {missing === 1 ? "workspace needs" : "workspaces need"} an admin invite <ArrowRight size={14} />
            </button>}
            {mailIssue && <button type="button" onClick={() => document.getElementById("ops-mail-title")?.focus()}>
              {dashboard.mail.failed ? `${dashboard.mail.failed} failed ${dashboard.mail.failed === 1 ? "email" : "emails"} in 24h` : dashboard.mail_mode === "test" ? "Email in test mode" : "Email disabled"} <ArrowRight size={14} />
            </button>}
            {(redisDown || layaDown) && <button type="button" onClick={() => document.getElementById("ops-service-title")?.focus()}>
              {[redisDown && "Redis bypassed", layaDown && "Laya delayed"].filter(Boolean).join(" · ")} <ArrowRight size={14} />
            </button>}
          </div>
        </section>
      )}
      <div className="ops-kpis" aria-label="Platform totals">
        {metrics.map(({ label, value, detail, icon: Icon }) => (
          <article className="ops-card ops-kpi" key={label}>
            <span className="ops-kpi-icon"><Icon size={17} aria-hidden="true" /></span>
            <div><span>{label}</span><strong>{number.format(value)}</strong><small>{detail}</small></div>
          </article>
        ))}
      </div>
      <div className="ops-overview-grid">
        <AssessmentChart days={dashboard.assessments} range={range} setRange={setRange} />
        <section className="ops-card ops-breakdown" aria-labelledby="ops-client-status">
          <div className="ops-card-heading">
            <div><h2 id="ops-client-status">Workspace onboarding</h2><p>First administrator invitation</p></div>
          </div>
          {dashboard.clients.length > 0 && (
            <div className="ops-status-bar" aria-hidden="true">
              {workspaceStatus.map(({ label, value, tone }) => value > 0 && <span key={label} className={tone} style={{ flexGrow: value }} />)}
            </div>
          )}
          <dl className="ops-stat-list">
            {workspaceStatus.map(({ label, value, tone }) => (
              <div key={label}><dt><span className={`ops-dot ${tone}`} aria-hidden="true" /><button type="button" onClick={() => openWorkspaces(label)}>{label} <ArrowRight size={13} /></button></dt><dd>{number.format(value)}</dd></div>
            ))}
          </dl>
          <button className="table-link" type="button" onClick={() => openWorkspaces()}>Manage workspaces&nbsp; →</button>
        </section>
      </div>
      {dashboard.services && <section className="ops-card" aria-labelledby="ops-service-title">
        <div className="ops-card-heading">
          <div><h2 tabIndex={-1} id="ops-service-title">Assessment services</h2>
            <p>Current API instance · Outstanding jobs across all workers</p></div>
          <span className="ops-meta"><Database size={14} aria-hidden="true" /> {dashboard.database === "postgres" ? "PostgreSQL" : "SQLite"}</span>
        </div>
        <dl className="ops-services">
          <div><dt>Redis cache</dt><dd data-alert={dashboard.services.redis === "bypassed"}>
            {{ready: "Connected", off: "Off", bypassed: "Bypassed"}[dashboard.services.redis]}</dd></div>
          <div><dt>Laya worker</dt><dd data-alert={["stopped", "recovering"].includes(dashboard.services.laya)}>
            {{ready: "Ready", idle: "On demand", starting: "Starting", stopped: "Restart on demand", recovering: "Retry pending"}[dashboard.services.laya]}</dd></div>
          <div><dt>Pending submissions</dt><dd>{number.format(dashboard.services.submissions)}</dd></div>
          <div><dt>Pending evidence checks</dt><dd>{number.format(dashboard.services.rubric_jobs)}</dd></div>
        </dl>
        {dashboard.services.redis === "bypassed" && <p className="ops-meta">Repeated requests may take longer. The API will retry Redis automatically.</p>}
        {["stopped", "recovering"].includes(dashboard.services.laya) &&
          <p className="ops-meta">Laya checks are delayed. Automatic scoring continues.</p>}
      </section>}
      <div className="ops-overview-grid">
        <section className="ops-card" aria-labelledby="ops-audit-title">
          <div className="ops-card-heading">
            <div><h2 id="ops-audit-title">Recent operations</h2><p>Workspace setup and invitation changes</p></div>
            <Clock3 size={18} aria-hidden="true" />
          </div>
          {dashboard.audit.length ? (
            <ul className="ops-audit">
              {dashboard.audit.map((event, index) => (
                <li key={event.occurred + "-" + index}>
                  <div><strong>{event.action}</strong><span>{event.workspace}</span></div>
                  <time dateTime={new Date(event.occurred * 1000).toISOString()}>{formatEvent.format(event.occurred * 1000)} IST</time>
                </li>
              ))}
            </ul>
          ) : <p className="ops-empty">Workspace activity will appear here as you onboard clients.</p>}
        </section>
        <section className="ops-card ops-breakdown" aria-labelledby="ops-mail-title">
          <div className="ops-card-heading">
            <div><h2 tabIndex={-1} id="ops-mail-title">Email delivery</h2><p>Provider {dashboard.mail_mode === "live" ? "configured" : dashboard.mail_mode === "test" ? "in test mode" : "disabled"}</p></div>
            <Mail size={18} aria-hidden="true" />
          </div>
          <dl className="ops-stat-list">
            <div><dt>Queued or scheduled</dt><dd>{number.format(dashboard.mail.pending)}</dd></div>
            <div><dt>Accepted · 24h</dt><dd>{number.format(dashboard.mail.sent)}</dd></div>
            <div><dt>Failed · 24h</dt><dd>{number.format(dashboard.mail.failed)}</dd></div>
            <div><dt>Skipped · 24h</dt><dd>{number.format(dashboard.mail.skipped)}</dd></div>
          </dl>
          {dashboard.mail.failed > 0 && <p className="ops-meta ops-mail-help">Check provider delivery logs before renewing invitations.</p>}
        </section>
      </div>
    </div>
  );
}

export function OperationsUsers({ dashboard }: { dashboard: Dashboard }) {
  const counts = totals(dashboard);
  return (
    <section className="ops-card ops-users" aria-labelledby="ops-role-title">
      <div className="ops-card-heading">
        <div><h2 id="ops-role-title">Accounts by role</h2><p>{number.format(counts.accounts)} registered accounts · {number.format(counts.google)} linked to Google</p></div>
        <UsersRound size={20} aria-hidden="true" />
      </div>
      <dl className="ops-role-list">
        {roles.map(([role, label]) => {
          const row = dashboard.users[role];
          return (
            <div key={role}>
              <dt>{label}</dt>
              <dd><strong>{number.format(row.accounts)}</strong><span>{number.format(row.google_linked)} linked to Google</span></dd>
              <div className="ops-role-bar" aria-hidden="true"><span style={{ width: `${counts.accounts ? row.accounts * 100 / counts.accounts : 0}%` }} /></div>
            </div>
          );
        })}
      </dl>
      <p className="ops-meta">Operator access is managed separately from workspace roles.</p>
    </section>
  );
}
