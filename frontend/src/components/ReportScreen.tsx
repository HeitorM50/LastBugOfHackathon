import { useEffect, useRef, useState } from "react";
import { analyze, AnalyzeError, type FailureKind } from "../analyze";
import { findExample } from "../examples";
import { FAILURES } from "../failures";
import { parseSkillLink, skillName } from "../link";
import { causeOf, explainVerdict, revealHidden, VERDICTS } from "../report";
import { examplesHref, inputHref } from "../route";
import type { AnalyzeResponse } from "../types";
import { ActionList } from "./ActionList";
import { Pack } from "./Pack";

type State =
  | { status: "waiting" }
  | { status: "done"; report: AnalyzeResponse }
  | { status: "failed"; kind: FailureKind; message?: string };

const LONG_WAIT_MS = 4000;
const NOT_OPENED = {
  title: "Not opened",
  text: "There is no report for this skill.",
};

async function load(input: string): Promise<State> {
  // The link comes from the address bar, so it may not have passed the form.
  const parsed = parseSkillLink(input);
  if (!parsed.ok) {
    return { status: "failed", kind: "invalid_link", message: parsed.message };
  }
  try {
    return { status: "done", report: await analyze(parsed.link) };
  } catch (error) {
    const kind = error instanceof AnalyzeError ? error.kind : "failed";
    return { status: "failed", kind };
  }
}

export function ReportScreen({ link }: { link: string }) {
  const [state, setState] = useState<State>({ status: "waiting" });
  const [attempt, setAttempt] = useState(0);
  const [selected, setSelected] = useState(0);
  const [picks, setPicks] = useState(0);
  const title = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let current = true;
    void load(link).then((next) => {
      if (!current) return;
      if (next.status === "done") {
        const cause = causeOf(next.report);
        setSelected(cause ? next.report.actions.indexOf(cause) : 0);
      }
      setState(next);
    });
    return () => {
      current = false;
    };
  }, [link, attempt]);

  const name =
    state.status === "done"
      ? revealHidden(state.report.skill)
      : revealHidden(skillName(link));
  const heading =
    state.status === "done"
      ? VERDICTS[state.report.verdict].title
      : state.status === "failed"
        ? FAILURES[state.kind].title
        : "Looking under the label";

  useEffect(() => {
    document.title = `${name}: ${heading} | SkillGap`;
    // Read the result out, unless the person already moved somewhere else.
    const focused = document.activeElement;
    if (focused?.tagName === "MAIN" || focused?.tagName === "H1") {
      title.current?.focus({ preventScroll: true });
    }
  }, [name, heading]);

  const report = state.status === "done" ? state.report : undefined;
  const failure = state.status === "failed" ? FAILURES[state.kind] : undefined;

  return (
    <div className={`stage ${report ? `on-${report.verdict}` : ""}`}>
      <div className="lead">
        {report && findExample(link) && (
          <p className="note">Example: this skill and its code are made up.</p>
        )}
        <h1
          ref={title}
          tabIndex={-1}
          className={failure ? "failure" : undefined}
        >
          <span className="skill">{name}</span> {heading}
        </h1>
        {report && (
          <>
            {report.promise.summary.trim() && (
              <p className="summary">
                Promise: {revealHidden(report.promise.summary)}
              </p>
            )}
            <p className="reason">{revealHidden(explainVerdict(report))}</p>
            <div className="next-step">
              <strong>{VERDICTS[report.verdict].nextStep}</strong>
              <span>{VERDICTS[report.verdict].detail}</span>
            </div>
          </>
        )}
        {state.status === "waiting" && <WaitingText />}
        {state.status === "failed" && (
          <>
            <p className="reason">{state.message ?? failure?.message}</p>
            <div className="choices">
              {failure?.retry ? (
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    setState({ status: "waiting" });
                    setAttempt(attempt + 1);
                    title.current?.focus({ preventScroll: true });
                  }}
                >
                  Try again
                </button>
              ) : (
                <a className="button" href={examplesHref}>
                  See the examples
                </a>
              )}
              <a href={inputHref}>Check another link</a>
            </div>
          </>
        )}
      </div>

      <div className="side">
        {report ? (
          <ActionList
            report={report}
            selected={selected}
            onSelect={(index) => {
              setSelected(index);
              setPicks(picks + 1);
            }}
          />
        ) : (
          <>
            {failure && <p className="link">{revealHidden(link)}</p>}
            <p className="reason">
              SkillGap only reads the files. It never runs them.
            </p>
          </>
        )}
        {!failure && (
          <p className="another">
            <a href={inputHref}>Check another link</a>
          </p>
        )}
      </div>

      <Pack
        name={name}
        state={
          report ? "open" : state.status === "waiting" ? "waiting" : "closed"
        }
        report={report}
        selected={selected}
        picks={picks}
        inside={failure ? NOT_OPENED : undefined}
      />
    </div>
  );
}

function WaitingText() {
  const [long, setLong] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setLong(true), LONG_WAIT_MS);
    return () => clearTimeout(timer);
  }, []);
  return (
    <p className="reason" role="status">
      {long
        ? "Still reading. Bigger skills take longer."
        : "Reading the skill's files. This can take several seconds."}
    </p>
  );
}
