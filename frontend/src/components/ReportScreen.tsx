import { useEffect, useState } from "react";
import { analyze, NotConnectedError } from "../analyze";
import { findExample } from "../examples";
import { parseSkillLink } from "../link";
import { revealHidden } from "../report";
import { examplesHref, inputHref } from "../route";
import type { AnalyzeResponse } from "../types";
import { Report } from "./Report";

type State =
  | { status: "loading" }
  | { status: "done"; report: AnalyzeResponse }
  | { status: "failed"; title: string; message: string };

async function load(input: string): Promise<State> {
  // The link comes from the address bar, so it may not have passed the form.
  const parsed = parseSkillLink(input);
  if (!parsed.ok) {
    return {
      status: "failed",
      title: "This link can't be checked",
      message: parsed.message,
    };
  }
  try {
    return { status: "done", report: await analyze(parsed.link) };
  } catch (error) {
    if (error instanceof NotConnectedError) {
      return {
        status: "failed",
        title: "Live analysis isn't connected yet",
        message:
          "The link looks right, but this version can't read it, so there is no report. Only the examples work for now.",
      };
    }
    return {
      status: "failed",
      title: "The check did not finish",
      message: "Something went wrong and there is no report. Try again.",
    };
  }
}

export function ReportScreen({ link }: { link: string }) {
  const [state, setState] = useState<State>({ status: "loading" });

  useEffect(() => {
    let current = true;
    void load(link).then((next) => {
      if (current) setState(next);
    });
    return () => {
      current = false;
    };
  }, [link]);

  useEffect(() => {
    if (state.status === "done") {
      document.title = `${state.report.skill} | SkillGap`;
    } else if (state.status === "failed") {
      document.title = `${state.title} | SkillGap`;
    }
  }, [state]);

  if (state.status === "done") {
    return (
      <Report report={state.report} isExample={findExample(link) !== undefined} />
    );
  }
  return (
    <div className="notice wrap" role="status">
      {state.status === "loading" ? (
        <p className="lead">Reading the skill's files…</p>
      ) : (
        <>
          <h1>{state.title}</h1>
          <p className="lead">{state.message}</p>
          <p className="notice-link">{revealHidden(link)}</p>
          <p className="notice-actions">
            <a className="button" href={examplesHref}>
              See the examples
            </a>
            <a href={inputHref}>Check another link</a>
          </p>
        </>
      )}
    </div>
  );
}
