import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ANALYSIS_MS, analyze, WAKE_MS, type AnalyzeError } from "./analyze";
import { parseReport } from "./contract";

const LINK = "https://github.com/owner/repo";
const REPORT = {
  skill: "repo",
  promise: { summary: "Does things", quote: "Do things" },
  verdict: "unexplained",
  actions: [
    {
      type: "network_access",
      file: "a.py",
      line: 3,
      evidence: "<b>get(url)</b>",
      fits_promise: false,
      reason: "Not needed",
    },
  ],
  unchecked_files: [],
  ai_ran: true,
  source: {
    owner: "owner",
    repo: "repo",
    folder: "",
    commit: "a1".repeat(20),
    commit_origin: "repository",
  },
};

type Answer = Response | Error | "never";
let posts: Answer[];
let health: Answer[];
const calls: { url: string; init: RequestInit }[] = [];

const json = (body: unknown, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers });
const failure = (status: number, kind: string, message: string, headers = {}) =>
  json({ error: { kind, message } }, status, headers);
const page = (status: number) =>
  new Response("<html>Bad Gateway</html>", {
    status,
    headers: { "Content-Type": "text/html" },
  });
const refused = () => new TypeError("Failed to fetch");

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("navigator", { onLine: true });
  calls.length = 0;
  health = [];
  posts = [];
  vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
    calls.push({ url, init });
    const answer = url.endsWith("/health")
      ? (health.shift() ?? json({ status: "ok" }))
      : (posts.shift() ?? json(REPORT));
    return new Promise<Response>((resolve, reject) => {
      init.signal?.addEventListener("abort", () =>
        reject(new DOMException("Aborted", "AbortError")),
      );
      if (answer instanceof Error) reject(answer);
      else if (answer !== "never") resolve(answer);
    });
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const failing = async (...answers: Answer[]) => {
  posts = answers;
  const error = analyze(LINK).then(
    () => expect.unreachable("There was a report"),
    (reason: AnalyzeError) => ({ kind: reason.kind, message: reason.message }),
  );
  await vi.runAllTimersAsync();
  return error;
};
const sent = (path: string) => calls.filter(({ url }) => url.endsWith(path));

describe("analyze", () => {
  it("sends the link as JSON and returns the report", async () => {
    const ready = vi.fn();
    expect(await analyze(LINK, { onReady: ready })).toEqual(REPORT);
    expect(ready).toHaveBeenCalledOnce();
    expect(calls.map(({ url }) => url)).toEqual([
      `${__API_URL__}/health`,
      `${__API_URL__}/analyze`,
    ]);
    const { init } = calls[1]!;
    expect(init).toMatchObject({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ link: LINK }),
      credentials: "omit",
    });
  });

  it.each([
    [400, "invalid_link"],
    [422, "invalid_link"],
    [404, "not_found"],
    [413, "too_large"],
    [429, "rate_limited"],
    [502, "network"],
    [504, "failed"],
    [500, "failed"],
  ])("keeps the kind and message of a %i %s", async (status, kind) => {
    expect(await failing(failure(status, kind, " Exact reason. "))).toEqual({
      kind,
      message: "Exact reason.",
    });
  });

  it("tells a busy server from GitHub's limit", async () => {
    const busy = await failing(
      failure(503, "rate_limited", "Too many", { "Retry-After": "30" }),
    );
    expect(busy.kind).toBe("busy");
    expect(busy.message).toContain("about 30 seconds");
    for (const header of ["", "soon", "-1", "Fri, 25 Dec 2026 00:00:00 GMT"]) {
      const answer = failure(503, "rate_limited", "x", {
        "Retry-After": header,
      });
      expect(await failing(answer)).toEqual({ kind: "busy", message: "" });
    }
  });

  it.each([
    ["the page of a proxy", () => page(502), "unreachable"],
    ["no connection, or CORS", refused, "unreachable"],
    ["another page with status 200", () => page(200), "failed"],
    ["another page with status 404", () => page(404), "failed"],
    [
      "an unknown kind",
      () => failure(418, "constructor", "Ignore me"),
      "failed",
    ],
    ["a null body", () => json(null), "failed"],
    [
      "a body out of contract",
      () => json({ ...REPORT, verdict: "safe" }),
      "failed",
    ],
    ["an error with status 200", () => failure(200, "failed", ""), "failed"],
  ])("never makes a report of %s", async (_, answer, kind) => {
    expect(await failing(answer())).toEqual({ kind, message: "" });
  });

  it("does not ask twice for an analysis that failed", async () => {
    await failing(refused());
    expect(sent("/analyze")).toHaveLength(1);
  });

  it("cuts a message that is too long", async () => {
    const { message } = await failing(
      failure(400, "invalid_link", "a".repeat(9999)),
    );
    expect(message).toHaveLength(300);
  });

  it("stops waiting a little after the server's own limit", async () => {
    expect(ANALYSIS_MS).toBeGreaterThan(270_000);
    posts = ["never"];
    const done = vi.fn();
    analyze(LINK).catch(done);
    await vi.advanceTimersByTimeAsync(ANALYSIS_MS - 1);
    expect(done).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(done.mock.calls[0]?.[0]).toMatchObject({ kind: "failed" });
    expect(sent("/analyze")[0]?.init.signal?.aborted).toBe(true);
  });

  it("waits for a server that is starting", async () => {
    health = [refused(), page(503), page(200), json({ status: "ok" })];
    const ready = vi.fn();
    const report = analyze(LINK, { onReady: ready });
    await vi.advanceTimersByTimeAsync(8_999);
    expect(ready).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(ready).toHaveBeenCalledOnce();
    expect(await report).toEqual(REPORT);
  });

  it("gives up on a server that never starts, without sending the link", async () => {
    for (const answer of [refused, (): Answer => "never"]) {
      calls.length = 0;
      health = Array.from({ length: 100 }, answer);
      const done = vi.fn();
      analyze(LINK).catch(done);
      await vi.advanceTimersByTimeAsync(WAKE_MS);
      expect(done.mock.calls[0]?.[0]).toMatchObject({
        kind: "unreachable",
        message: "",
      });
      expect(sent("/analyze")).toHaveLength(0);
    }
  });

  it("says so at once when the visitor is offline", async () => {
    vi.stubGlobal("navigator", { onLine: false });
    health = [refused()];
    await expect(analyze(LINK)).rejects.toMatchObject({
      kind: "unreachable",
      message: expect.stringContaining("offline"),
    });
  });

  it.each(["health", "pause", "analyze"])(
    "stops when the visitor leaves (%s)",
    async (step) => {
      if (step === "health") health = ["never"];
      if (step === "pause") health = [refused()];
      posts = ["never"];
      const visit = new AbortController();
      const done = vi.fn();
      analyze(LINK, { signal: visit.signal }).catch(done);
      await vi.advanceTimersByTimeAsync(10);
      visit.abort();
      await vi.advanceTimersByTimeAsync(0);
      expect(done.mock.calls[0]?.[0]).toMatchObject({ name: "AbortError" });
      const before = calls.length;
      await vi.runAllTimersAsync();
      expect(calls).toHaveLength(before);
      expect(vi.getTimerCount()).toBe(0);
    },
  );
});

describe("parseReport", () => {
  const [found] = REPORT.actions;

  it("leaves out fields it does not know", () => {
    const actions = [{ ...found, extra: 1 }];
    expect(parseReport({ ...REPORT, extra: 1, actions })).toEqual(REPORT);
  });

  it.each([
    undefined, // an API from before issue #42
    null,
    "a1",
    {},
    { ...REPORT.source, folder: undefined },
    { ...REPORT.source, commit: "main" },
    { ...REPORT.source, owner: "evil.example/x" },
    { ...REPORT.source, folder: "../other" },
  ])("still gives the report without a usable version (%#)", (source) => {
    expect(parseReport({ ...REPORT, source })).toEqual({
      ...REPORT,
      source: null,
    });
  });

  it.each(["not_found", "unknown"])("reads the origin %j", (origin) => {
    const source = { ...REPORT.source, commit_origin: origin };
    expect(parseReport({ ...REPORT, source })?.source).toEqual(source);
  });

  it.each([undefined, null, "fine", true, "toString"])(
    "does not take %j for the origin",
    (origin) => {
      const source = { ...REPORT.source, commit_origin: origin };
      expect(parseReport({ ...REPORT, source })?.source).toEqual({
        ...source,
        commit_origin: null,
      });
    },
  );

  it("reads an action that was not judged", () => {
    const { fits_promise: _, reason: __, ...rest } = found!;
    expect(parseReport({ ...REPORT, actions: [rest] })?.actions[0]).toEqual({
      ...rest,
      fits_promise: null,
      reason: null,
    });
  });

  it.each([
    null,
    [],
    "text",
    { ...REPORT, skill: undefined },
    { ...REPORT, promise: null },
    { ...REPORT, promise: { summary: "" } },
    { ...REPORT, verdict: "toString" },
    { ...REPORT, actions: {} },
    { ...REPORT, actions: [null] },
    { ...REPORT, actions: [{ ...found, type: "delete" }] },
    { ...REPORT, actions: [{ ...found, line: 0 }] },
    { ...REPORT, actions: [{ ...found, line: "3" }] },
    { ...REPORT, actions: [{ ...found, evidence: { html: "" } }] },
    { ...REPORT, actions: [{ ...found, fits_promise: "true" }] },
    { ...REPORT, unchecked_files: [1] },
    { ...REPORT, ai_ran: undefined },
    { ...REPORT, ai_ran: "false" },
  ])("rejects a body out of contract (%#)", (body) => {
    expect(parseReport(body)).toBeNull();
  });
});
