import { ArrowRight, Check, X } from "lucide-react";
import { SampleTokenMeter } from "./assessment-mock";
import {
  sampleAssessment,
  sampleSteps,
  sampleTotal,
} from "./sample-assessment";

export function SampleScorecard() {
  const { score, rubricFlags, publicCases, hiddenCount, verification, regression } =
    sampleAssessment;
  return (
    <div
      className="home-score-grid"
      role="group"
      aria-label="Sample assessment report"
    >
      <article className="home-score-tile home-score-main" data-score-card>
        <h3>Sample scorecard</h3>
        <div className="home-score-number">
          <strong>
            <span data-score-total aria-hidden="true">
              {sampleTotal}
            </span>
            <span className="home-sr-only">{sampleTotal}</span>
          </strong>
          <span>points across four criteria</span>
        </div>
        <div className="home-score-bar" aria-hidden="true">
          {score.map(({ label, points, color }) => (
            <span
              key={label}
              data-color={color}
              style={{ flexBasis: points + "%" }}
            />
          ))}
        </div>
        <dl className="home-score-legend">
          {score.map(({ label, points, color }) => (
            <div key={label} data-color={color}>
              <dt>
                <i aria-hidden="true" />
                {label}
              </dt>
              <dd>{points}</dd>
            </div>
          ))}
        </dl>
      </article>

      <article className="home-score-tile home-score-evidence">
        <h3>Prompt evidence</h3>
        <blockquote>“{sampleSteps[0].prompt}”</blockquote>
        <ul className="home-rubric-flags" aria-label="Rubric flags">
          {rubricFlags.map((flag) => (
            <li key={flag}>
              <Check size={13} aria-hidden="true" /> {flag}
            </li>
          ))}
        </ul>
      </article>

      <article className="home-score-tile home-score-tests">
        <h3>Test results</h3>
        <dl className="home-results-list">
          <div>
            <dt>Public tests</dt>
            <dd>
              <Check size={15} aria-hidden="true" /> {publicCases.length}/
              {publicCases.length} passed
            </dd>
          </div>
          <div>
            <dt>Hidden tests</dt>
            <dd>
              <Check size={15} aria-hidden="true" /> {hiddenCount}/{hiddenCount}{" "}
              passed
            </dd>
          </div>
        </dl>
      </article>

      <article className="home-score-tile">
        <h3>Token budget</h3>
        <SampleTokenMeter spent={sampleSteps[2].spent} />
      </article>

      <article className="home-score-tile">
        <h3>Prompt evidence</h3>
        <p className="home-review-adjustment">Verification <b>10 / 10</b></p>
        <p className="home-review-reason">{verification}</p>
      </article>

      <article className="home-score-tile">
        <h3>Debug round</h3>
        <p className="home-debug-case">{regression.test.name}</p>
        <p className="home-debug-results">
          <span>
            <X size={15} aria-hidden="true" /> <code>{regression.actual}</code>{" "}
            failed
          </span>
          <ArrowRight size={15} aria-hidden="true" />
          <span>
            <Check size={15} aria-hidden="true" />{" "}
            <code>{regression.test.expected}</code> passed
          </span>
        </p>
      </article>
    </div>
  );
}
