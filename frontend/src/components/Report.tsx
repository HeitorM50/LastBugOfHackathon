import { explainVerdict, revealHidden, VERDICTS } from "../report";
import { inputHref } from "../route";
import type { AnalyzeResponse } from "../types";
import { ActionItem } from "./ActionItem";
import { Pieces } from "./Pieces";

interface Props {
  report: AnalyzeResponse;
  isExample: boolean;
}

// Everything in the report comes from files written by strangers. Render it as
// text only: never dangerouslySetInnerHTML, never as a link.
export function Report({ report, isExample }: Props) {
  const { skill, promise, verdict, actions, unchecked_files: unchecked } = report;
  const copy = VERDICTS[verdict];

  return (
    <article>
      <section className={`verdict v-${verdict}`} aria-labelledby="verdict-title">
        <div className="wrap verdict-grid">
          <div className="verdict-text">
            {isExample && (
              <p className="example-note">
                Example: this skill and its code are made up.
              </p>
            )}
            <h1 id="verdict-title">
              <span className="verdict-skill">{revealHidden(skill)}</span>{" "}
              <span className="verdict-name">{copy.title}</span>
            </h1>
            <p className="verdict-reason">{revealHidden(explainVerdict(report))}</p>
            <p className="next-step">
              <strong>Next step: {copy.nextStep}</strong>
              <span>{copy.detail}</span>
            </p>
          </div>
          <Pieces verdict={verdict} labels />
        </div>
      </section>

      <div className="wrap report-body">
        <section className="promise" aria-labelledby="promise-title">
          <h2 id="promise-title">What it promises</h2>
          <p className="promise-summary">
            {revealHidden(promise.summary) || "No promise was found."}
          </p>
          {promise.quote && (
            <figure>
              <blockquote>“{revealHidden(promise.quote)}”</blockquote>
              <figcaption>In the skill's own words</figcaption>
            </figure>
          )}
        </section>

        <div className="findings">
          <section aria-labelledby="actions-title">
            <h2 id="actions-title">What it does</h2>
            {actions.length === 0 ? (
              <p>No actions were found in the files SkillGap checked.</p>
            ) : (
              <ul className="actions">
                {actions.map((action, index) => (
                  // The list never changes order, and two findings can be identical.
                  <ActionItem key={index} action={action} />
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="unchecked-title">
            <h2 id="unchecked-title">Files that could not be checked</h2>
            {unchecked.length === 0 ? (
              <p>None reported.</p>
            ) : (
              <>
                <p>
                  For example, a program without readable code, or a file that
                  is too large. SkillGap does not know what they do.
                </p>
                <ul className="unchecked">
                  {unchecked.map((file, index) => (
                    <li key={index}>{revealHidden(file)}</li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>

        <p className="report-end">
          <a href={inputHref}>Check another link</a>
        </p>
      </div>
    </article>
  );
}
