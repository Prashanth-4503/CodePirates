import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { BookOpen, RotateCcw } from "lucide-react";
import { format, type Session } from "./types";
import "./practice-feedback.css";

const coaching: Record<string, { tip: string; guide: string }> = {
  contract: {
    tip: "Start with the inputs and the result you expect. Try “Given these values, return … when …”",
    guide: "efficient-prompting",
  },
  constraints: {
    tip: "Name one implementation limit from the brief. For example, ask the assistant to preserve the function signature and use only the standard library.",
    guide: "efficient-prompting",
  },
  examples: {
    tip: "Give a boundary input and its expected output together. Explain what makes that case different.",
    guide: "efficient-prompting",
  },
  verification: {
    tip: "Ask for a check that could catch a wrong solution. Try “Verify the smallest valid input and compare it with the expected result.”",
    guide: "verifying-ai-code",
  },
  evidence: {
    tip: "Attach a failed public test to your next prompt. Name the case, what you expected and what the code returned instead.",
    guide: "debugging-with-evidence",
  },
  focus: {
    tip: "Ask for one targeted repair and say what must keep working. Try “Change only the failing branch and rerun the passing examples.”",
    guide: "writing-better-follow-ups",
  },
};

function nextStep(session: Session) {
  const { score, challenge } = session;
  const missed = score.rubric.filter(row => row.points < row.maximum && coaching[row.id])
    .sort((a, b) => (b.maximum - b.points) - (a.maximum - a.points))[0];
  if (missed) {
    const { guide, tip } = coaching[missed.id];
    const example = challenge.cases.find(test => !test.hidden);
    const check = example && ["examples", "verification"].includes(missed.id)
      ? " Try the public case “" + example.name + "”." : "";
    return { title: missed.label + " · " + format(missed.points) + "/" + missed.maximum,
      tip: tip + check, guide, excerpt: missed.evidence?.trim() };
  }
  if (score.build < 30 || score.debug < 20) {
    return score.build < 30
      ? { title: "Test the boundaries", tip: "Check each rule in the brief against an example the public tests don’t cover. Then check the build again.", guide: "verifying-ai-code" }
      : { title: "Verify the repair", tip: "Pass the build checks to reach debugging. Compare the failing output with the expected value, then ask for one targeted repair.", guide: "debugging-with-evidence" };
  }
  return { title: "Try the same task in fewer tokens",
    tip: "Keep the same checks. In follow-ups, describe just the change you need instead of repeating the brief.",
    guide: "working-with-token-budgets" };
}

export function PracticeFeedback({ session, practice }: { session: Session; practice: boolean }) {
  const account = useSearchParams().get("account") === "1";
  const { title, tip, guide, excerpt } = nextStep(session);
  const retry = (account ? "/workspace?view=candidate#retry=" : "/assessments?challenge=")
    + encodeURIComponent(session.challenge.id);
  return (
    <section className="practice-feedback" aria-labelledby="practice-focus">
      <div className="practice-coach">
        <div>
          <span>Next practice goal</span>
          <h3 id="practice-focus">{title}</h3>
          {excerpt && (
            <blockquote>
              <strong>Your prompt</strong> “{excerpt.length > 210 ? excerpt.slice(0, 210) + "…" : excerpt}”
            </blockquote>
          )}
          <p>{tip}</p>
        </div>
        <div className="practice-links">
          <Link href={"/labs/" + guide} className="studio-btn quiet" prefetch={false}>
            <BookOpen size={16} />{account ? "Read the Labs guide" : "Sign in for Labs"}
          </Link>
          {practice && <Link href={retry} className="studio-btn accent">
            <RotateCcw size={15} /> Practice again
          </Link>}
        </div>
      </div>
      {!!session.score.rubric.length && (
        <details>
          <summary>Why you earned {format(session.score.quality + session.score.improvement)} of 50 prompt points</summary>
          <dl>
            {session.score.rubric.map(row => (
              <div key={row.id}>
                <dt>{row.label} · {format(row.points)}/{row.maximum}</dt>
                <dd>{row.reason}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </section>
  );
}
