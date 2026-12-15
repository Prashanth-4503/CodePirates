import Image from "next/image";
import Link from "next/link";
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  Heart,
} from "lucide-react";
import { Logo } from "../components/identity";
import { AssessmentWalkthrough } from "../components/home/assessment-walkthrough";
import { HeroScene } from "../components/home/hero-scene";
import { HomeNav } from "../components/home/home-nav";
import { ProofSprite } from "../components/home/proof-sprite";
import { SampleScorecard } from "../components/home/sample-scorecard";
import { HomeScrollMotion } from "../components/home/scroll-motion";
import "./home.css";

const questions = [
  {
    title: "Can I practice without a camera?",
    answer:
      "Yes. Personal practice runs on the honor system. No camera, mic or room photos are required. Practice scores are for learning only. When an organization invites you to an assessment, use its check-in link for a separate, proctored attempt.",
  },
  {
    title: "Why assess how someone prompts AI?",
    answer:
      "A good prompt gives the assistant a problem it can act on and a result the developer can check. We look for clear constraints, useful examples, and follow-up prompts that respond to what actually happened.",
  },
  {
    title: "Where do algorithm practice and coding puzzles fit?",
    answer:
      "Coding puzzles help build fluency with algorithms and data structures. ProofLoop assesses the everyday skill of guiding an assistant, checking its work, and explaining a repair when a test fails.",
  },
  {
    title: "Why does a bug appear after the tests pass?",
    answer:
      "That’s the start of the debug round. The passing solution is held fixed while a small change breaks a public case. Candidates inspect the mismatch, tell the assistant what went wrong, and run the tests again after the repair.",
  },
  {
    title: "Does using fewer tokens earn a higher score?",
    answer:
      "The meter helps candidates plan what to ask next. The score awards points for prompt quality, how prompts improve, and the results of the build and debug tests.",
  },
  {
    title: "Can an evaluator see why points were awarded?",
    answer:
      "Yes. The scorecard connects rubric decisions to candidate prompts and test evidence. Scoring is automatic. Authorized evaluators can adjust rubric points with a recorded reason.",
  },
];

const reasons = [
  {
    sprite: "bubble",
    title: "Write a precise prompt",
    description:
      "Give the assistant a clear goal, the inputs, and a result you can check.",
  },
  {
    sprite: "tile",
    title: "Check the edge cases",
    description:
      "Run the tests and look at boundary values before trusting the draft.",
  },
  {
    sprite: "bug",
    title: "Explain the fix",
    description:
      "Trace the failure, describe what broke, and ask for a focused repair.",
  },
] as const;

const driveSteps = [
  {
    title: "Import a roster",
    description: "Upload an Excel file with candidate details.",
  },
  {
    title: "Assign challenges",
    description: "Choose a challenge pool for the batch.",
  },
  {
    title: "Candidates check in",
    description: "Open access at the scheduled time.",
  },
  {
    title: "Review scorecards",
    description: "See each candidate’s prompts and tests.",
  },
];

const practice = [
  {
    label: "PromptProof Labs",
    art: "/labs/notebook.webp",
    kind: "labs",
    description:
      "Read illustrated guides to better prompts, debugging, and token budgets.",
  },
  {
    label: "Prompt Circuit",
    art: "/game/solstice/formula.webp",
    kind: "circuit",
    description:
      "Take a solo practice lap or race a friend to find the better prompt.",
  },
];

const footerLinks = [
  {
    heading: "Product",
    links: [
      { label: "How it works", href: "#workflow" },
      { label: "Scoring", href: "#scorecard" },
      { label: "Placement drives", href: "#placement-drives" },
    ],
  },
  {
    heading: "Practice",
    links: [
      { label: "Candidate practice", href: "#candidate-practice" },
      { label: "Sample assessment", href: "/assessments" },
    ],
  },
  {
    heading: "Company",
    links: [
      { label: "For teams", href: "/teams" },
      { label: "Hiring workspace", href: "/workspace" },
      { label: "Sign in", href: "/sign-in" },
      { label: "Candidate check-in", href: "/join" },
    ],
  },
];

export default function LandingPage() {
  return (
    <div className="public-site home-studio">
      <a className="home-skip" href="#home-main">
        Skip to content
      </a>
      <HomeNav />
      <main id="home-main" tabIndex={-1}>
        <HomeScrollMotion />
        <section className="home-hero" aria-labelledby="hero-heading">
          <div className="home-hero-stage">
            <HeroScene />
            <div className="home-hero-copy">
              <p className="home-eyebrow">AI-assisted coding assessments</p>
              <h1 id="hero-heading">
                See how <br />
                developers <span className="home-handline">work.<svg viewBox="0 0 228 26" preserveAspectRatio="none" aria-hidden="true">
                  <path pathLength="1" d="M5 18Q107 -1 222 12Q165 12 98 22" />
                </svg></span>
              </h1>
              <p className="home-hero-lede">
                Guide AI, test its code and repair a surprise bug. Practice camera-free or assess your team under a real token budget.
              </p>
              <div className="home-hero-actions">
                <Link className="studio-btn accent" href="/assessments">
                  Start practicing{" "}
                  <ArrowUpRight size={17} aria-hidden="true" />
                </Link>
                <Link className="studio-btn quiet" href="/teams">
                  For teams{" "}
                  <ArrowRight size={17} aria-hidden="true" />
                </Link>
              </div>
              <ul className="home-hero-chips" aria-label="Assessment features">
                {[
                  "Public + hidden tests",
                  "Live token budget",
                  "Explainable scoring",
                ].map((label) => (
                  <li key={label}>
                    <Check size={14} aria-hidden="true" /> {label}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        <section
          className="home-width home-section home-why"
          aria-labelledby="why-heading"
        >
          <div className="home-heading" data-home-reveal>
            <h2 id="why-heading">How engineers work with AI</h2>
            <p>
              Getting a draft is quick. ProofLoop lets hiring teams see the
              decisions that follow.
            </p>
          </div>
          <ol className="home-reasons">
            {reasons.map(({ title, description, sprite }, index) => (
              <li
                key={title}
                data-home-reveal
                style={{ animationDelay: index * 70 + "ms" }}
              >
                <ProofSprite id={sprite} />
                <h3>{title}</h3>
                <p>{description}</p>
              </li>
            ))}
          </ol>
        </section>

        <section
          className="home-width home-section"
          id="workflow"
          aria-labelledby="workflow-heading"
        >
          <div className="home-heading" data-home-reveal>
            <h2 id="workflow-heading">How it works</h2>
            <p>See how a candidate uses AI to solve a coding task.</p>
          </div>
          <AssessmentWalkthrough />
        </section>

        <section
          className="home-width home-section"
          id="scorecard"
          aria-labelledby="scoring-heading"
        >
          <div className="home-heading" data-home-reveal>
            <h2 id="scoring-heading">Scoring</h2>
            <p>
              See where the score came from. AI drafts code, a rubric grades
              prompts, and tests run in an isolated sandbox. Token use is reported separately.
            </p>
          </div>
          <SampleScorecard />
          <Link
            className="home-text-link home-practice-access"
            href="/workspace?view=candidate"
          >
            Open candidate workspace <ArrowRight size={17} aria-hidden="true" />
          </Link>
        </section>

        <section
          className="home-width home-section"
          id="placement-drives"
          aria-labelledby="placement-heading"
        >
          <div className="home-heading" data-home-reveal>
            <h2 id="placement-heading">Placement drives</h2>
            <p>
              Import an Excel roster, assign challenges from a pool, and
              schedule check-in for the batch.
            </p>
          </div>
          <ol className="home-drive-steps">
            {driveSteps.map(({ title, description }, index) => (
              <li
                key={title}
                data-home-reveal
                style={{ animationDelay: index * 70 + "ms" }}
              >
                <span aria-hidden="true">{index + 1}</span>
                <h3>{title}</h3>
                <p>{description}</p>
              </li>
            ))}
          </ol>
          <Link className="home-text-link" href="/teams#sample">
            See an evaluator report <ArrowRight size={17} aria-hidden="true" />
          </Link>
        </section>

        <section
          className="home-width home-section"
          id="candidate-practice"
          aria-labelledby="practice-heading"
        >
          <div className="home-practice" data-home-reveal>
            <div className="home-practice-intro">
              <p className="home-eyebrow">For candidates</p>
              <h2 id="practice-heading">Practice between assessments</h2>
              <p>Learn a technique, then put it to use in a prompt race.</p>
              <Link className="home-text-link" href="/workspace?view=candidate">
                Open candidate workspace <ArrowRight size={17} aria-hidden="true" />
              </Link>
            </div>
            {practice.map(({ label, kind, art, description }) => (
              <article className="home-practice-feature" key={label} data-kind={kind}>
                <div className="home-practice-art" aria-hidden="true">
                  {kind === "circuit" && (
                    <svg viewBox="0 0 260 116" fill="none">
                      <path d="m9 74 74-31M14 91l64-27m87-34 77-28m-53 41 54-21m-72 43 54-20" />
                      <path d="M213 69v26m-13-13h26m-185-60v15m-7-7h15" />
                    </svg>
                  )}
                  <Image src={art} alt="" width={200} height={120} unoptimized />
                </div>
                <h3>{label}</h3>
                <p>{description}</p>
              </article>
            ))}
          </div>
        </section>

        <section
          className="home-width home-section home-faq"
          id="faq"
          aria-labelledby="faq-heading"
        >
          <div className="home-heading" data-home-reveal>
            <h2 id="faq-heading">A few good questions</h2>
            <ProofSprite id="bug" />
          </div>
          <div className="home-faq-list">
            {questions.map(({ title, answer }) => (
              <details name="home-faq-answers" key={title}>
                <summary>
                  {title}
                  <ChevronDown size={18} aria-hidden="true" />
                </summary>
                <p>{answer}</p>
              </details>
            ))}
          </div>
        </section>

        <section
          className="home-width home-section"
          aria-labelledby="final-heading"
        >
          <div className="home-final" data-home-reveal>
            <div>
              <h2 id="final-heading">See ProofLoop in action</h2>
              <p>
                See how your team can assess candidates or track progress across a training cohort.
              </p>
              <Link className="studio-btn accent" href="/teams#demo">
                Request a demo{" "}
                <ArrowUpRight size={17} aria-hidden="true" />
              </Link>
            </div>
            <Image
              className="home-final-person"
              src="/doodles/workbench.webp"
              width={470}
              height={300}
              alt=""
              unoptimized
            />
          </div>
        </section>
      </main>

      <footer className="home-footer">
        <div className="home-width home-footer-main">
          <Logo />
          {footerLinks.map(({ heading, links }) => (
            <div key={heading}>
              <h2>{heading}</h2>
              <ul>
                {links.map(({ label, href }) => (
                  <li key={href}>
                    <Link href={href}>{label}</Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <div className="home-width home-footer-credit">
          <Heart size={15} aria-hidden="true" /> Made with love at Hexaware by
          Team Codepirates
        </div>
      </footer>
    </div>
  );
}
