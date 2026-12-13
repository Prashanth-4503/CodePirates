/** The same little paper guide appears at check-in and while pages load. */
export function CheckBuddy({ loading = false }: { loading?: boolean }) {
  return <svg viewBox="0 0 132 104" className={loading ? "paper-loop" : "check-buddy"} fill="none"
    stroke="#231e38" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <ellipse cx="64" cy="96" rx="37" ry="4" fill="#a69ee0" stroke="none" opacity=".5" />
    <g className="paper-hop">
      <path d="M50 74q-5 13-1 18l-11 1m35-21 6 18h10" />
      <path fill="#ac9cf9" d="M30 22 88 9l14 60-59 15Z"/>
      <path fill="#fffdf3" d="M36 15 82 6l16 14 7 45-59 12Z"/>
      <path fill="#e1fb95" d="m82 6 3 17 13-3Z"/>
      <path d="M56 37v5m18-9 1 5m-14 9q8 8 14-2M42 50Q22 53 21 36m-7 0 7 3 6-7m75 15q11 1 13-14" />
      <path d="m53 62 35-7" stroke="#7363d6"/>
      {!loading && <g transform="rotate(-8 70 60)">
        <rect x="71" y="43" width="48" height="33" rx="7" fill="#e1fb95"/>
        <circle cx="95" cy="60" r="11" fill="#fff"/>
        <path d="m90 60 4 4 7-8M79 49h3"/>
      </g>}
    </g>
    <path d="m13 19 7 4M24 9l3 9m85 7 9-6" stroke="#927af1"/>
  </svg>;
}

export function DoodleLoading({ label, centered = false }: { label: string; centered?: boolean }) {
  return <span className={"doodle-loading" + (centered ? " doodle-loading-centered" : "")} role="status">
    <CheckBuddy loading /><span>{label}</span>
  </span>;
}
