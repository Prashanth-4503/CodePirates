import type { Metadata } from "next";
import Image from "next/image";
import Link from "next/link";
import { ArrowDown, ArrowUpRight } from "lucide-react";
import { Logo, StudioFooter } from "../../components/identity";
import { PilotForm } from "./pilot-form";
import "./teams.css";

export const metadata: Metadata = {
  title: "ProofLoop for teams",
  description: "Explore a sample evaluator report and request a pilot for AI-assisted coding assessments.",
};

const scores = [
  ["Prompt quality", 30, 40, "Clear inputs, edge case and test request. No implementation constraint."],
  ["Prompt improvement", 10, 10, "Identified the mismatch and asked for a focused repair."],
  ["Build tests", 30, 30, "All six tests passed before the bug was added."],
  ["Debug tests", 20, 20, "All six passed again after the repair."],
] as const;

export default function Teams() {
  return (
    <div className="public-site teams-page">
      <header className="studio-header studio-width">
        <Logo />
        <nav aria-label="Teams">
          <a href="#sample">Evaluator report</a>
          <a href="#pilot">Request a pilot</a>
        </nav>
        <Link className="studio-signin" href="/workspace">Workspace sign-in <ArrowUpRight size={14} /></Link>
      </header>
      <main className="studio-width">
        <section className="teams-hero">
          <div>
            <p className="teams-kicker">ProofLoop for teams</p>
            <h1>Can your team fix what AI gets wrong?</h1>
            <p>Give everyone a coding task and a token budget. Once the tests pass, ProofLoop introduces a bug. See who can explain the failure and guide AI to a fix.</p>
            <div className="teams-actions">
              <a className="studio-btn accent" href="#pilot">Request a pilot <ArrowDown size={16} /></a>
              <a className="studio-btn quiet" href="#sample">See a sample report</a>
            </div>
          </div>
          <Image src="/doodles/workbench.webp" width={470} height={300} priority unoptimized alt="" />
        </section>

        <article id="sample" className="teams-report" aria-labelledby="teams-sample-title">
          <div className="teams-report-head">
            <div>
              <p className="teams-kicker">Sample evaluator report</p>
              <h2 id="teams-sample-title">Invoice Total</h2>
              <p>Illustrative data · Identity redacted · Python</p>
            </div>
            <div className="teams-total"><strong>{scores.reduce((sum, row) => sum + row[1], 0)}</strong> / 100</div>
          </div>
          <div className="teams-report-grid">
            <dl>
              {scores.map(([criterion, points, max, reason]) => (
                <div key={criterion}>
                  <dt>{criterion}</dt>
                  <dd>{points} / {max}</dd>
                  <dd>{reason}</dd>
                </div>
              ))}
            </dl>
            <section className="teams-evidence">
              <h3>First prompt</h3>
              <blockquote>“Given a list of prices and quantities, return the invoice total in cents. For an empty invoice, return 0. Test the empty list.”</blockquote>
              <p>After bug injection · Empty invoice</p>
              <code>Expected 0 · Received 1</code>
              <h3>Repair prompt</h3>
              <blockquote>“Empty invoice returned 1 instead of 0. Fix the zero result, preserve other totals and rerun the tests.”</blockquote>
            </section>
          </div>
          <div className="teams-usage"><strong>2,140 of 8,000 tokens used</strong><span>Token use is reported separately and does not change the score.</span></div>
        </article>

        <section id="pilot" aria-labelledby="teams-pilot-title">
          <div>
            <p className="teams-kicker">Get started</p>
            <h2 id="teams-pilot-title">Plan your first pilot</h2>
            <p>Run a baseline and a follow-up with a training cohort, schedule a placement drive or invite candidates individually.</p>
            <p>Our team reviews your request and can contact you at your work email to discuss setup. This form does not create an account.</p>
          </div>
          <PilotForm />
        </section>
      </main>
      <StudioFooter />
    </div>
  );
}
