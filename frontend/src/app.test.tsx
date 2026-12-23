import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { analyze, NotConnectedError } from "./analyze";
import { Report } from "./components/Report";
import { EXAMPLES } from "./examples";
import { parseSkillLink } from "./link";
import { explainVerdict, fitLabel, revealHidden, VERDICTS } from "./report";
import { parseRoute, reportHref } from "./route";
import type { Action, AnalyzeResponse, Verdict } from "./types";

const action = (over: Partial<Action> = {}): Action => ({
  type: "network_access",
  file: "a.py",
  line: 3,
  evidence: "requests.get(url)",
  fits_promise: null,
  reason: null,
  ...over,
});

const response = (over: Partial<AnalyzeResponse> = {}): AnalyzeResponse => ({
  skill: "demo",
  promise: { summary: "Does things", quote: "Do things" },
  verdict: "matches",
  actions: [],
  unchecked_files: [],
  ...over,
});

const html = (report: AnalyzeResponse) =>
  renderToStaticMarkup(<Report report={report} isExample={false} />);

describe("parseSkillLink", () => {
  it.each([
    ["https://github.com/owner/repo", "https://github.com/owner/repo"],
    ["  github.com/owner/repo/ ", "https://github.com/owner/repo"],
    ["https://GitHub.com/owner/repo.git", "https://github.com/owner/repo"],
    [
      "https://github.com/owner/repo/tree/main/skills/a%20b?tab=readme#top",
      "https://github.com/owner/repo/tree/main/skills/a%20b",
    ],
  ])("accepts %s", (input, link) => {
    expect(parseSkillLink(input)).toEqual({ ok: true, link });
  });

  it.each([
    "",
    "markdown-kit",
    "http://github.com/owner/repo",
    "https://github.com",
    "https://github.com/owner",
    "https://github.com/owner/",
    "https://gitlab.com/owner/repo",
    "https://github.com.evil.example/owner/repo",
    "https://github.com@evil.example/owner/repo",
    "https://user:pass@github.com/owner/repo",
    "https://github.com:8443/owner/repo",
    "https://github.com/owner/repo/blob/main/SKILL.md",
    "https://github.com/owner/repo/issues",
    "https://github.com/owner/repo/tree",
    "https://github.com/owner/../repo",
    "https://github.com/owner/repo/tree/main/%2e%2e",
    "https://github.com/owner/re po",
    "https://github.com/owner/%ff",
    "javascript:alert(1)",
  ])("rejects %j with a message", (input) => {
    const result = parseSkillLink(input);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).not.toBe("");
  });
});

describe("analyze", () => {
  it("returns the four examples, one per verdict", async () => {
    const reports = await Promise.all(EXAMPLES.map((e) => analyze(e.link)));
    expect(new Set(reports.map((r) => r.verdict)).size).toBe(4);
    expect(reports[0]).toMatchObject({
      skill: "markdown-kit",
      verdict: "contradicts",
      actions: [
        { type: "download_and_execute", file: "scripts/doctor.mjs", line: 8 },
      ],
    });
  });

  it("never returns a report for a link without a mock", async () => {
    await expect(analyze("https://github.com/owner/repo")).rejects.toThrow(
      NotConnectedError,
    );
  });

  it("keeps example links valid and reachable through the address bar", () => {
    for (const { link } of EXAMPLES) {
      expect(parseSkillLink(link)).toEqual({ ok: true, link });
      expect(parseRoute(reportHref(link))).toEqual({ screen: "report", link });
    }
    expect(parseRoute("#/report/%E0%A4%A")).toEqual({ screen: "input" });
  });
});

describe("explainVerdict", () => {
  it("uses the reason of the serious action first", () => {
    const actions = [
      action({ fits_promise: false, reason: "Minor" }),
      action({ type: "send_secrets", fits_promise: false, reason: "Major" }),
    ];
    expect(explainVerdict(response({ verdict: "contradicts", actions }))).toBe(
      "Major.",
    );
  });

  it("does not repeat a reason that argues against the verdict", () => {
    const actions = [
      action({ type: "hide_from_user", fits_promise: true, reason: "All good" }),
    ];
    const text = explainVerdict(response({ verdict: "contradicts", actions }));
    expect(text).toContain("Hides something from you");
    expect(text).not.toContain("All good");
  });

  it("says so when actions were not judged", () => {
    const text = explainVerdict(
      response({ verdict: "unexplained", actions: [action()] }),
    );
    expect(text).toContain("not judged");
    expect(fitLabel(action())).toBe("Not judged yet");
  });

  it("never claims every action fits when one was not judged", () => {
    const actions = [action({ fits_promise: true }), action()];
    expect(explainVerdict(response({ actions }))).toContain("not judged");
  });
});

describe("Report", () => {
  it.each(Object.keys(VERDICTS) as Verdict[])(
    "renders %s with empty lists",
    (verdict) => {
      const page = html(response({ verdict }));
      expect(page).toContain(VERDICTS[verdict].title);
      expect(page).toContain(VERDICTS[verdict].nextStep);
      expect(page).toContain("No actions were found");
      expect(page).toContain("None reported");
    },
  );

  it("never says safe or secure", () => {
    for (const { report } of EXAMPLES) {
      expect(html(report)).not.toMatch(/\b(safe|safely|secure|guaranteed?)\b/i);
    }
  });

  it("renders skill content as text, not HTML", () => {
    const bad = "<img src=x onerror=alert(1)>";
    const page = html(
      response({
        skill: bad,
        promise: { summary: bad, quote: bad },
        verdict: "unexplained",
        actions: [
          action({ file: bad, evidence: bad, reason: bad, fits_promise: false }),
        ],
        unchecked_files: [bad],
      }),
    );
    expect(page).not.toContain("<img");
    expect(page).toContain("&lt;img");
  });

  it("makes hidden and reordering characters visible", () => {
    expect(revealHidden("a\u202eb\u200bc")).toBe("a[U+202E]b[U+200B]c");
    expect(revealHidden("ação 日本 \n\tok")).toBe("ação 日本 \n\tok");
  });
});
