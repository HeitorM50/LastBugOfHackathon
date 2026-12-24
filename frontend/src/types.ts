// Mirrors backend/app/schemas.py. Change both together.

export type Verdict =
  "matches" | "unexplained" | "contradicts" | "could_not_verify";

export type ActionType =
  | "network_access"
  | "command_execution"
  | "secret_access"
  | "download_and_execute"
  | "send_secrets"
  | "hide_from_user";

export interface SkillPromise {
  summary: string;
  quote: string;
}

export interface Action {
  type: ActionType;
  file: string;
  line: number; // 1-based
  evidence: string;
  fits_promise: boolean | null; // null until the action is judged
  reason: string | null;
}

/**
 * Whether the commit belongs to the repository. GitHub also shows commits of
 * forks and pull requests at its address. "not_found" does not prove a fork.
 */
export type CommitOrigin = "repository" | "not_found" | "unknown";

/** The version that was checked, with the branch already turned into a commit. */
export interface Source {
  owner: string;
  repo: string;
  folder: string; // "" for the whole repository
  commit: string; // 40 hexadecimal digits
  commit_origin: CommitOrigin | null; // null: the API did not say it
}

export interface AnalyzeResponse {
  skill: string;
  promise: SkillPromise;
  verdict: Verdict;
  actions: Action[];
  unchecked_files: string[];
  ai_ran: boolean; // false: only the rules ran, and no action was judged
  // The API always sends it. null: an example, or an answer without a usable one,
  // like that of an older API during a deploy.
  source: Source | null;
}
