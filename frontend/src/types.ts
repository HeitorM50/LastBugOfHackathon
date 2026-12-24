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

export interface AnalyzeResponse {
  skill: string;
  promise: SkillPromise;
  verdict: Verdict;
  actions: Action[];
  unchecked_files: string[];
  ai_ran: boolean; // false: only the rules ran, and no action was judged
}
