import { findExample } from "./examples";
import type { AnalyzeResponse } from "./types";

/** The link is valid, but there is no backend to analyze it yet. */
export class NotConnectedError extends Error {
  override name = "NotConnectedError";
}

/**
 * Stand-in for POST /analyze: takes a GitHub link, returns the contract.
 * Issue #8 replaces the body of this function with the real request.
 */
export async function analyze(link: string): Promise<AnalyzeResponse> {
  const example = findExample(link);
  if (!example) {
    throw new NotConnectedError("Live analysis is not connected yet.");
  }
  return example.report;
}
