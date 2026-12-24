import type { Action, ActionType, AnalyzeResponse, Verdict } from "./types";

interface VerdictCopy {
  title: string;
  nextStep: string;
  detail: string;
  meaning: string; // for people who have not seen a report yet
}

export const VERDICTS: Record<Verdict, VerdictCopy> = {
  matches: {
    title: "Matches the promise",
    nextStep: "Check the list and decide",
    detail: "SkillGap only knows what it found. Are you fine with each action?",
    meaning:
      "What we found in the files fits the description. You still decide.",
  },
  unexplained: {
    title: "Unexplained",
    nextStep: "Ask the author",
    detail: "Find out why the skill needs this before you install it.",
    meaning: "The files do something the description never mentions.",
  },
  contradicts: {
    title: "Contradicts the promise",
    nextStep: "Do not install",
    detail: "The line of code in the white band is the reason.",
    meaning: "The files do something that goes against the description.",
  },
  could_not_verify: {
    title: "Could not verify",
    nextStep: "Treat as a risk",
    detail:
      "We could not check everything in this skill. That is not an accusation: there may be a good reason. Look at the unchecked part, or ask the author, before you install it.",
    meaning:
      "We could not check everything, such as a program or code nobody can read. It doesn't mean that the skill is bad.",
  },
};

export const ACTION_LABELS: Record<ActionType, string> = {
  network_access: "Connects to the internet",
  command_execution: "Runs a command on your computer",
  secret_access: "Reads a secret, such as a password or token",
  download_and_execute: "Downloads and runs a program",
  send_secrets: "Sends your secrets somewhere else",
  hide_from_user: "Hides something from you",
};

// Same three as the backend rule (issue #5). Used for wording only: the verdict
// always comes from the response.
const SERIOUS: ReadonlySet<ActionType> = new Set([
  "download_and_execute",
  "send_secrets",
  "hide_from_user",
]);

export function sentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

export function fitLabel(action: Action): string {
  if (action.fits_promise === false) return "Does not fit the promise";
  if (SERIOUS.has(action.type)) return "Serious, whatever the promise says";
  return action.fits_promise
    ? "Fits the promise"
    : "Not compared with the promise";
}

/** What the cut shows: one action, or the files nobody could read. */
export type Choice = number | "files";

/** The first thing to show is what decided the verdict. */
export function firstPick(report: AnalyzeResponse): Choice {
  if (
    report.unchecked_files.length > 0 &&
    (report.verdict === "could_not_verify" || report.actions.length === 0)
  ) {
    return "files";
  }
  const cause = causeOf(report);
  return cause ? report.actions.indexOf(cause) : 0;
}

/**
 * Without the AI there is only half a check: what the files do, and nobody to
 * compare it with the promise. That says nothing bad about the skill, so there
 * is no advice against it. A serious action still decides the verdict alone.
 */
export const PARTIAL = {
  notice:
    "Partial check: the AI was not available. Try again later for a full one.",
  nextStep: "Try again later",
  detail:
    "This is only a partial check. Until there is a full one, we can't tell you if the skill does what it says.",
  noPromise: "Not read this time",
};

/** "Check the list" makes no sense when there is no list. */
const NOTHING_FOUND = {
  nextStep: "Read it, then decide",
  detail:
    "SkillGap found no action to show you. That is a good sign, not a guarantee.",
};

export function adviceFor({
  verdict,
  actions,
  ai_ran,
}: Pick<AnalyzeResponse, "verdict" | "actions" | "ai_ran">): {
  nextStep: string;
  detail: string;
} {
  if (verdict === "matches" && actions.length === 0) return NOTHING_FOUND;
  return ai_ran || verdict !== "could_not_verify" ? VERDICTS[verdict] : PARTIAL;
}

/** The action behind the verdict, if there is one. */
export function causeOf({
  verdict,
  actions,
}: Pick<AnalyzeResponse, "verdict" | "actions">): Action | undefined {
  const serious =
    verdict === "contradicts"
      ? actions.find((a) => SERIOUS.has(a.type))
      : undefined;
  return serious ?? actions.find((a) => a.fits_promise === false);
}

/** The contract has no reason for the verdict itself, so build one sentence. */
export function explainVerdict({
  verdict,
  actions,
  unchecked_files: unchecked,
  ai_ran,
}: AnalyzeResponse): string {
  if (verdict === "could_not_verify") {
    if (!ai_ran) {
      const looked =
        "SkillGap looked for actions in the files, but nothing compared them with the promise.";
      if (unchecked.length === 0) return looked;
      return `${looked} ${unchecked.length === 1 ? "1 file" : `${unchecked.length} files`} could not be checked.`;
    }
    if (unchecked.length === 0)
      return "Part of this skill could not be checked.";
    return unchecked.length === 1
      ? "1 file could not be checked, so SkillGap can't tell what it does."
      : `${unchecked.length} files could not be checked, so SkillGap can't tell what they do.`;
  }

  if (verdict === "matches") {
    if (actions.length === 0) {
      return "SkillGap found no actions in the files it checked.";
    }
    if (actions.every((a) => a.fits_promise === true)) {
      return actions.length === 1
        ? "The one action found fits what the skill says it does."
        : `${actions.length === 2 ? "Both" : `All ${actions.length}`} actions found fit what the skill says it does.`;
    }
    return "SkillGap found no action that goes against the promise, but some were not judged.";
  }

  const cause = causeOf({ verdict, actions });
  if (cause) {
    // A reason written for "it fits" would argue against the verdict.
    if (cause.fits_promise === false && cause.reason?.trim()) {
      return sentence(cause.reason);
    }
    return `One action needs an explanation: "${ACTION_LABELS[cause.type]}".`;
  }
  if (verdict === "unexplained" && actions.length > 0) {
    return "Some actions were not judged yet, so they may not fit the promise.";
  }
  return verdict === "contradicts"
    ? "What the skill does goes against what it says."
    : "The skill does something its promise does not mention.";
}

/**
 * Skill files can carry characters that reorder or hide text on screen. Show
 * them as codes, so the line on screen is the line in the file.
 */
export function revealHidden(text: string): string {
  return text.replace(
    /[\u061c\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff\u{e0000}-\u{e007f}]/gu,
    (char) =>
      `[U+${char.codePointAt(0)!.toString(16).toUpperCase().padStart(4, "0")}]`,
  );
}
