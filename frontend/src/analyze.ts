import { findExample } from "./examples";
import type { AnalyzeResponse } from "./types";

/** Why there is no report. Each kind has its own text in failures.ts. */
export type FailureKind =
  | "not_connected" // the link is valid, but there is no backend yet
  | "invalid_link"
  | "not_found"
  | "too_large"
  | "rate_limited"
  | "network"
  | "failed"; // anything else

export class AnalyzeError extends Error {
  override name = "AnalyzeError";
  readonly kind: FailureKind;

  constructor(kind: FailureKind) {
    super(kind);
    this.kind = kind;
  }
}

/**
 * Stand-in for POST /analyze: takes a GitHub link, returns the contract.
 * Issue #8 replaces the body of this function with the real request, and throws
 * an AnalyzeError when there is no report.
 */
export async function analyze(link: string): Promise<AnalyzeResponse> {
  const example = findExample(link);
  if (!example) throw new AnalyzeError("not_connected");
  return example.report;
}
