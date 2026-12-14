import type { Challenge } from "./types";

const goals: Record<string, string> = {
  "retry-scheduler": "Work out how long to wait before the next retry. Handle overdue jobs and exhausted retries.",
  "invoice-total": "Calculate an invoice total in cents from item prices and quantities. Include empty invoices.",
  "usage-rollup": "Add up usage for each account, including accounts with zero activity.",
};

export function challengeGoal(challenge: Challenge) {
  const goal = Object.hasOwn(goals, challenge.id) && goals[challenge.id];
  return (challenge.version === 1 && goal) || challenge.description.split(/(?<=[.!?])\s+/)[0];
}

// Ink and highlighter sketches, drawn on the same 72-unit grid.
export function ChallengeSketch({ id }: { id: string }) {
  return (
    <svg aria-hidden="true" className="challenge-sketch" width="72" height="72"
      viewBox="0 0 72 72" fill="none" stroke="var(--studio-ink)" strokeWidth="1.9"
      strokeLinecap="round" strokeLinejoin="round">
      {id === "retry-scheduler" ? (
        <g transform="rotate(-9 36 36)">
          <path fill="#cac6ff" d="M22 10Q10 3 6 18L9 23ZM45 10Q58 1 63 17L60 20Z"/>
          <path d="M22 55L17 63M49 55L54 63M30 7H39M35 7V13"/>
          <path fill="#fff" d="M35 12C68 12 69 61 35 60C4 61 2 13 35 12Z"/>
          <path fill="#e4fb9d" d="M35 17C61 16 61 56 35 55C10 55 8 18 35 17Z"/>
          <path d="M35 20v2M50 36h2M35 50v2M19 36h2"/>
          <path className="sketch-hand" d="M35 25V36L44 39" strokeWidth="2.6"/>
          <path d="M5 10L2 7M10 6L9 2M61 5L64 2M65 10L69 8"/>
        </g>
      ) : id === "invoice-total" ? (
        <g transform="rotate(8 36 36)">
          <path fill="#c7c1ff" d="M10 41V16Q10 10 16 10H47L41 41Z"/>
          <path fill="#fff" d="M15 10H52Q58 10 58 16V62L51 58L45 63L39 59L32 63L26 58L20 62V17Q20 10 15 10Z"/>
          <path d="M28 21H39M28 28H35M28 35H37M47 21H51M47 28H51M47 35H51M27 41H51"/>
          <path d="M28 49L51 48" stroke="#e4fb9d" strokeWidth="7"/>
          <path d="M29 49H37M44 49H51"/>
          <g className="sketch-coin">
            <circle cx="17" cy="48" r="12" fill="#ffe1ac"/>
            <path d="M20 43Q13 41 14 46C14 48 21 47 20 51Q19 54 13 52M17 41V55"/>
          </g>
        </g>
      ) : id === "usage-rollup" ? (
        <>
          <path fill="#e4fb9d" d="M10 56V40L22 39V56Z"/>
          <path fill="#c7c1ff" d="M29 56L28 31H41V56Z"/>
          <path fill="#ffd4bd" d="M48 56V21L60 20L61 56Z"/>
          <path d="M5 57L66 56M14 62H46"/>
          <path className="sketch-rise" d="M9 29Q17 12 27 18T52 6M43 6L53 5L52 14"/>
          <path d="M58 10Q63 10 64 4Q65 10 70 10Q64 11 64 16Q63 11 58 10Z" fill="#e4fb9d"/>
        </>
      ) : (
        <g transform="rotate(-6 36 36)">
          <rect x="7" y="13" width="58" height="46" rx="6" fill="#eeecff"/>
          <path d="M7 24H65M14 19H15M21 19H22M27 35L20 41L27 47M45 35L52 41L45 47M39 32L33 50"/>
        </g>
      )}
    </svg>
  );
}
