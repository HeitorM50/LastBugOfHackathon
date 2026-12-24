import { parseReport } from "./contract";
import type { AnalyzeResponse } from "./types";

/** Why there is no report. Each kind has its own text in failures.ts. */
export type FailureKind =
  // From the API: {"error": {"kind", "message"}}.
  | "invalid_link"
  | "not_found"
  | "too_large"
  | "rate_limited"
  | "network" // the server could not reach GitHub
  | "failed" // anything else
  // Only known here.
  | "busy" // the server is at its limit of analyses at the same time
  | "unreachable"; // no answer from our server

const SERVER_KINDS: ReadonlySet<unknown> = new Set<FailureKind>([
  "invalid_link",
  "not_found",
  "too_large",
  "rate_limited",
  "network",
  "failed",
]);

export class AnalyzeError extends Error {
  override name = "AnalyzeError";
  readonly kind: FailureKind;

  /** An empty message means the text of failures.ts. */
  constructor(kind: FailureKind, message = "") {
    super(message);
    this.kind = kind;
  }
}

/** A free server that was asleep needs about a minute to start. */
export const WAKE_MS = 100_000;
const WAKE_RETRY_MS = 3_000;
/** An analysis can wait 20 s for a place, and the server stops it at 270 s. */
export const ANALYSIS_MS = 305_000;
const MAX_MESSAGE = 300;

interface Options {
  /** Aborted when the visitor leaves: nobody is waiting for the answer. */
  signal?: AbortSignal;
  /** The server is up, and the analysis starts now. */
  onReady?: () => void;
}

/** Asks for the report of a GitHub link. Throws an AnalyzeError without one. */
export async function analyze(
  link: string,
  { signal, onReady }: Options = {},
): Promise<AnalyzeResponse> {
  await waitForServer(signal);
  onReady?.();

  const { response, body } = await request(
    "/analyze",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ link }),
    },
    ANALYSIS_MS,
    signal,
  );
  if (!response.ok) throw failureOf(response, body);
  const report = parseReport(body);
  if (!report) throw new AnalyzeError("failed");
  return report;
}

/** Wakes a sleeping server while the visitor is still reading the page. */
export function wakeServer(): void {
  request("/health", {}, WAKE_MS).catch(() => {
    // Then analyze() waits for it, and says so.
  });
}

/**
 * While a free server starts, its host may hold the request, answer with its
 * own page, or refuse it. All of them mean: ask again.
 */
async function waitForServer(signal?: AbortSignal): Promise<void> {
  const end = Date.now() + WAKE_MS;
  for (;;) {
    try {
      const { body } = await request("/health", {}, end - Date.now(), signal);
      if (isObject(body) && body.status === "ok") return;
    } catch (error) {
      if (!(error instanceof AnalyzeError)) throw error; // the visitor left
    }
    if (!navigator.onLine) {
      throw new AnalyzeError(
        "unreachable",
        "You seem to be offline. Check your connection and try again.",
      );
    }
    if (Date.now() + WAKE_RETRY_MS >= end) {
      throw new AnalyzeError("unreachable");
    }
    await pause(WAKE_RETRY_MS, signal);
  }
}

/** The answer, with its body as JSON, or undefined if it is something else. */
async function request(
  path: string,
  init: RequestInit,
  limit: number,
  signal?: AbortSignal,
): Promise<{ response: Response; body: unknown }> {
  const stop = new AbortController();
  const leave = () => stop.abort(signal?.reason);
  if (signal?.aborted) leave();
  signal?.addEventListener("abort", leave);
  let late = false;
  const timer = setTimeout(() => {
    late = true;
    stop.abort();
  }, limit);
  try {
    const response = await fetch(__API_URL__ + path, {
      ...init,
      signal: stop.signal,
      credentials: "omit",
      cache: "no-store",
    });
    return { response, body: parseJson(await response.text()) };
  } catch (error) {
    if (signal?.aborted) throw error;
    if (late) {
      throw new AnalyzeError(
        "failed",
        "There was no answer after almost five minutes, so SkillGap stopped waiting. Try again later.",
      );
    }
    // Refused, cut, or blocked by CORS: a browser does not say which one.
    throw new AnalyzeError("unreachable");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", leave);
  }
}

function failureOf(response: Response, body: unknown): AnalyzeError {
  const error = isObject(body) ? body.error : undefined;
  if (!isObject(error)) {
    // Not from our API: the page of a proxy whose server is down.
    return new AnalyzeError(response.status >= 500 ? "unreachable" : "failed");
  }
  if (response.status === 503) {
    const seconds = Number(response.headers.get("Retry-After") ?? NaN);
    return new AnalyzeError(
      "busy",
      seconds > 0 && seconds <= 3600
        ? `SkillGap is checking other skills right now. Try again in about ${Math.ceil(seconds)} seconds.`
        : "",
    );
  }
  if (!SERVER_KINDS.has(error.kind)) return new AnalyzeError("failed");
  return new AnalyzeError(
    error.kind as FailureKind,
    typeof error.message === "string"
      ? error.message.trim().slice(0, MAX_MESSAGE)
      : "",
  );
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

function pause(milliseconds: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const leave = () => {
      clearTimeout(timer);
      reject(signal?.reason);
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", leave);
      resolve();
    }, milliseconds);
    signal?.addEventListener("abort", leave, { once: true });
  });
}
