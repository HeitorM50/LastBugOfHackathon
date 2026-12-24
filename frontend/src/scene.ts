import { useEffect, useMemo, useState } from "react";
import { analyze, AnalyzeError, type FailureKind } from "./analyze";
import { findExample } from "./examples";
import { FAILURES } from "./failures";
import { parseSkillLink, skillName } from "./link";
import { firstPick, revealHidden, VERDICTS, type Choice } from "./report";
import { exampleHref, parseRoute, type Route } from "./route";
import type { AnalyzeResponse } from "./types";

/** Everything one screen needs. The cut shuts between one and the next. */
export type Scene =
  | { kind: "home" }
  | { kind: "waiting"; link: string }
  | { kind: "failed"; link: string; failure: FailureKind; message?: string }
  | {
      kind: "done";
      link: string; // for an example, its address in this site
      example: boolean; // made up: never the answer to a real link
      report: AnalyzeResponse;
      pick: Choice;
    };

const HOME: Scene = { kind: "home" };

/** What an address shows at once: everything, except the report of a link. */
function firstScene(route: Route): Scene {
  if (route.screen === "report") return { kind: "waiting", link: route.link };
  const report =
    route.screen === "example" ? findExample(route.skill) : undefined;
  if (!report) return HOME;
  return {
    kind: "done",
    link: exampleHref(report.skill),
    example: true,
    report,
    pick: firstPick(report),
  };
}

async function load(
  link: string,
  signal: AbortSignal,
  onReady: () => void,
): Promise<Scene> {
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
    const report = await analyze(parsed.link, { signal, onReady });
    return {
      kind: "done",
      link,
      example: false,
      report,
      pick: firstPick(report),
    };
  } catch (error) {
    return error instanceof AnalyzeError
      ? { kind: "failed", link, failure: error.kind, message: error.message }
      : { kind: "failed", link, failure: "failed" };
  }
}

/** The scene this address asks for. It can change while the cut is moving. */
export function useScene(hash: string) {
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<Scene | null>(null);
  /** The server answered, so what is left to wait for is the analysis. */
  const [reading, setReading] = useState(false);
  const first = useMemo(() => firstScene(parseRoute(hash)), [hash]);
  const link = first.kind === "waiting" ? first.link : null;

  useEffect(() => {
    if (link === null) return;
    const visit = new AbortController();
    // Not at once: the server goes on with an analysis nobody waits for, so an
    // address that is left right away should not start one.
    const timer = setTimeout(() => {
      void load(link, visit.signal, () => setReading(true)).then((next) => {
        if (!visit.signal.aborted) setLoaded(next);
      });
    });
    return () => {
      clearTimeout(timer);
      visit.abort();
      setReading(false);
    };
  }, [link, attempt]);

  // What was loaded, or chosen in an example, belongs to one address.
  useEffect(() => () => setLoaded(null), [hash, attempt]);

  const isLoaded =
    loaded !== null &&
    loaded.kind !== "home" &&
    first.kind !== "home" &&
    loaded.link === first.link;
  return {
    scene: isLoaded ? loaded : first,
    reading,
    retry: () => setAttempt((n) => n + 1),
    choose: (pick: Choice) =>
      setLoaded((now) => {
        const from = now ?? first;
        return from.kind === "done" ? { ...from, pick } : now;
      }),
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
        heading: "Checking the skill",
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
