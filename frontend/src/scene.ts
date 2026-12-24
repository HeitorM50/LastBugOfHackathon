import { useEffect, useMemo, useState } from "react";
import { analyze, AnalyzeError, type FailureKind } from "./analyze";
import { FAILURES } from "./failures";
import { parseSkillLink, skillName } from "./link";
import { firstPick, revealHidden, VERDICTS, type Choice } from "./report";
import type { Route } from "./route";
import type { AnalyzeResponse } from "./types";

/** Everything one screen needs. The cut shuts between one and the next. */
export type Scene =
  | { kind: "home" }
  | { kind: "waiting"; link: string }
  | { kind: "failed"; link: string; failure: FailureKind; message?: string }
  | { kind: "done"; link: string; report: AnalyzeResponse; pick: Choice };

const HOME: Scene = { kind: "home" };

async function load(link: string): Promise<Scene> {
  // The link comes from the address bar, so it may not have passed the form.
  const parsed = parseSkillLink(link);
  if (!parsed.ok) {
    return {
      kind: "failed",
      link,
      failure: "invalid_link",
      message: parsed.message,
    };
  }
  try {
    const report = await analyze(parsed.link);
    return { kind: "done", link, report, pick: firstPick(report) };
  } catch (error) {
    const failure = error instanceof AnalyzeError ? error.kind : "failed";
    return { kind: "failed", link, failure };
  }
}

/** The scene this address asks for. It can change while the cut is moving. */
export function useScene(route: Route) {
  const link = route.screen === "report" ? route.link : null;
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<Scene | null>(null);
  const waiting = useMemo<Scene>(
    () => (link === null ? HOME : { kind: "waiting", link }),
    [link],
  );

  useEffect(() => {
    if (link === null) return;
    let current = true;
    void load(link).then((next) => {
      if (current) setLoaded(next);
    });
    return () => {
      current = false;
      setLoaded(null);
    };
  }, [link, attempt]);

  const isLoaded =
    loaded !== null && loaded.kind !== "home" && loaded.link === link;
  return {
    scene: isLoaded ? loaded : waiting,
    retry: () => setAttempt((n) => n + 1),
    choose: (pick: Choice) =>
      setLoaded((now) => (now?.kind === "done" ? { ...now, pick } : now)),
  };
}

export function sceneTitle(scene: Scene): { name: string; heading: string } {
  switch (scene.kind) {
    case "home":
      return {
        name: "SkillGap",
        heading: "check an AI skill before you install it",
      };
    case "waiting":
      return {
        name: revealHidden(skillName(scene.link)),
        heading: "Reading the files",
      };
    case "failed":
      return {
        name: revealHidden(skillName(scene.link)),
        heading: FAILURES[scene.failure].title,
      };
    case "done":
      return {
        name: revealHidden(scene.report.skill),
        heading: VERDICTS[scene.report.verdict].title,
      };
  }
}
