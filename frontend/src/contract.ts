import { versionLink } from "./link";
import type {
  Action,
  ActionType,
  AnalyzeResponse,
  CommitOrigin,
  SkillPromise,
  Source,
  Verdict,
} from "./types";

const VERDICTS: Record<Verdict, true> = {
  matches: true,
  unexplained: true,
  contradicts: true,
  could_not_verify: true,
};

const ACTION_TYPES: Record<ActionType, true> = {
  network_access: true,
  command_execution: true,
  secret_access: true,
  download_and_execute: true,
  send_secrets: true,
  hide_from_user: true,
};

const ORIGINS: Record<CommitOrigin, true> = {
  repository: true,
  not_found: true,
  unknown: true,
};

const text = (value: unknown): value is string => typeof value === "string";
const oneOf = <T extends string>(
  names: Record<T, true>,
  value: unknown,
): value is T => text(value) && Object.hasOwn(names, value);

function fieldsOf(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : {};
}

function parsePromise(value: unknown): SkillPromise | null {
  const { summary, quote } = fieldsOf(value);
  return text(summary) && text(quote) ? { summary, quote } : null;
}

function parseAction(value: unknown): Action | null {
  const {
    type,
    file,
    line,
    evidence,
    fits_promise = null,
    reason = null,
  } = fieldsOf(value);
  if (!oneOf(ACTION_TYPES, type) || !text(file) || !text(evidence)) return null;
  if (!Number.isSafeInteger(line) || (line as number) < 1) return null;
  if (fits_promise !== null && typeof fits_promise !== "boolean") return null;
  if (reason !== null && !text(reason)) return null;
  return { type, file, line: line as number, evidence, fits_promise, reason };
}

/** Without it there is still a report, only without its version and its link. */
function parseSource(value: unknown): Source | null {
  const { owner, repo, folder, commit, commit_origin } = fieldsOf(value);
  if (!text(owner) || !text(repo) || !text(folder) || !text(commit)) return null;
  const source = {
    owner,
    repo,
    folder,
    commit,
    commit_origin: oneOf(ORIGINS, commit_origin) ? commit_origin : null,
  };
  return versionLink(source) ? source : null;
}

/**
 * The report in the body of an answer, or null if it is not one. A field this
 * page does not know is left out, so the API can add one first.
 */
export function parseReport(body: unknown): AnalyzeResponse | null {
  const {
    skill,
    promise: givenPromise,
    verdict,
    actions: givenActions,
    unchecked_files: unchecked,
    ai_ran,
    source,
  } = fieldsOf(body);
  const promise = parsePromise(givenPromise);
  if (!text(skill) || !promise || !oneOf(VERDICTS, verdict)) return null;
  if (!Array.isArray(givenActions) || typeof ai_ran !== "boolean") return null;
  if (!Array.isArray(unchecked) || !unchecked.every(text)) return null;

  const actions = givenActions.map(parseAction);
  if (!actions.every((action) => action !== null)) return null;
  return {
    skill,
    promise,
    verdict,
    actions,
    unchecked_files: unchecked,
    ai_ran,
    source: parseSource(source),
  };
}
