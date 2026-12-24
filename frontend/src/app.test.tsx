import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { analyze, AnalyzeError } from "./analyze";
import { ReportRest, reportView } from "./components/Report";
import {
  advance,
  depthOf,
  openingFor,
  resist,
  settle,
  shut,
  type Goal,
  type Opening,
} from "./cut/motion";
import { SHAPES } from "./cut/shapes";
import { EXAMPLES } from "./examples";
import { FAILURES } from "./failures";
import { parseSkillLink, skillName } from "./link";
import {
  causeOf,
  explainVerdict,
  firstPick,
  fitLabel,
  revealHidden,
  VERDICTS,
} from "./report";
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

const html = (report: AnalyzeResponse) => {
  const scene = {
    kind: "done",
    link: "https://github.com/owner/repo",
    report,
    pick: firstPick(report),
  } as const;
  const { lead, content, above, below } = reportView(scene);
  return renderToStaticMarkup(
    <>
      {lead}
      {above}
      {content}
      {below}
      <ReportRest scene={scene} pick={scene.pick} onPick={() => {}} />
    </>,
  );
};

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
    "https://github.com/owner/repo/tree/main/a%00b",
    "https://github.com/owner/repo/tree/main/a%2Fb",
    "https://github.com/owner/%ff",
    "javascript:alert(1)",
  ])("rejects %j with a message", (input) => {
    const result = parseSkillLink(input);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).not.toBe("");
  });
});

describe("skillName", () => {
  it("names the skill from its link", () => {
    expect(skillName("https://github.com/owner/repo.git")).toBe("repo");
    expect(skillName("https://github.com/o/r/tree/main/my%20skill")).toBe(
      "my skill",
    );
    expect(skillName("not a link")).toBe("Unknown skill");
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
    await expect(analyze("https://github.com/owner/repo")).rejects.toEqual(
      new AnalyzeError("not_connected"),
    );
  });

  it("keeps example links valid and reachable through the address bar", () => {
    for (const { link } of EXAMPLES) {
      expect(parseSkillLink(link)).toEqual({ ok: true, link });
      expect(parseRoute(reportHref(link))).toEqual({ screen: "report", link });
    }
    expect(parseRoute("#/report/%E0%A4%A")).toEqual({
      screen: "home",
      examples: false,
    });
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
      action({
        type: "hide_from_user",
        fits_promise: true,
        reason: "All good",
      }),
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

describe("causeOf", () => {
  it("points at the action behind the verdict", () => {
    const actions = [
      action({ fits_promise: true }),
      action({ fits_promise: false }),
      action({ type: "download_and_execute" }),
    ];
    expect(causeOf({ verdict: "contradicts", actions })).toBe(actions[2]);
    expect(causeOf({ verdict: "unexplained", actions })).toBe(actions[1]);
    expect(causeOf({ verdict: "matches", actions: [] })).toBeUndefined();
  });
});

describe("report", () => {
  it.each(Object.keys(VERDICTS) as Verdict[])(
    "renders %s with empty lists",
    (verdict) => {
      const page = html(
        response({ verdict, promise: { summary: "", quote: "" } }),
      );
      expect(page).toContain("No promise was found");
      expect(page).toContain("No actions found");
      expect(page).toContain(VERDICTS[verdict].title);
      expect(page).toContain("none reported");
    },
  );

  it("lists every unchecked file when there are too many for the cut", () => {
    const files = Array.from({ length: 12 }, (_, i) => `bin/file-${i}`);
    const page = html(
      response({ verdict: "could_not_verify", unchecked_files: files }),
    );
    for (const file of files) expect(page).toContain(`${file}<`);
    expect(page).toContain("and 9 more files");
  });

  it("never says safe or secure", () => {
    const words = [
      ...EXAMPLES.map(({ report }) => html(report) + explainVerdict(report)),
      JSON.stringify(VERDICTS),
      JSON.stringify(FAILURES),
    ];
    for (const text of words) {
      expect(text).not.toMatch(/\b(safe|safely|secure|guaranteed?)\b/i);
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
          action({
            file: bad,
            evidence: bad,
            reason: bad,
            fits_promise: false,
          }),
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

describe("firstPick", () => {
  it("shows what decided the verdict", () => {
    const actions = [
      action({ fits_promise: true }),
      action({ fits_promise: false }),
    ];
    expect(firstPick(response({ verdict: "unexplained", actions }))).toBe(1);
    expect(firstPick(response({ actions, unchecked_files: ["a"] }))).toBe(1);
    expect(
      firstPick(
        response({
          verdict: "could_not_verify",
          actions,
          unchecked_files: ["a"],
        }),
      ),
    ).toBe("files");
    expect(firstPick(response())).toBe(0);
  });
});

describe("shapes", () => {
  it("tells the four results apart without color", () => {
    const shapes = Object.values(SHAPES).map(
      ({ shift, slice, hatched, words }) =>
        JSON.stringify([shift, slice, hatched, words.length]),
    );
    expect(new Set(shapes).size).toBe(4);
  });
});

describe("the cut", () => {
  const range = { rest: 100, max: 260 };

  const run = (start: Opening, goal: Goal, fps: number) => {
    let opening = start;
    for (let i = 0; i < fps * 4; i++) {
      const next = advance(opening, goal, range, 1 / fps);
      opening = next.opening;
      expect(opening.lead).toBeGreaterThanOrEqual(0);
      expect(opening.trail).toBeGreaterThanOrEqual(0);
      if (next.done) return { opening, seconds: i / fps };
    }
    throw new Error("It never came to rest");
  };

  it("uncovers all of its content, however tall", () => {
    for (const content of [40, 170, 900, 3000]) {
      const opening = openingFor(content);
      expect((opening - depthOf(opening)) * 2).toBeGreaterThanOrEqual(content);
      expect((opening - depthOf(opening)) * 2).toBeLessThan(content + 4);
    }
  });

  it("follows the pointer exactly, and less past the end", () => {
    const held = advance(shut(), { kind: "held", at: 137 }, range, 1 / 60);
    expect(held.opening.lead).toBe(137);
    expect(resist(500, range.max)).toBeLessThan(range.max + 31);
    expect(resist(500, range.max)).toBeGreaterThan(range.max);
    expect(resist(-50, range.max)).toBe(0);
  });

  it("always comes to rest after a pull, with both halves together", () => {
    for (const fps of [20, 60, 144]) {
      for (const leadSpeed of [-4000, -300, 0, 300, 4000]) {
        for (const at of [0, 4, 100, 180, 290]) {
          const start = { lead: at, leadSpeed, trail: at / 2, trailSpeed: 0 };
          const { opening } = run(start, { kind: "free" }, fps);
          expect(opening.trail).toBe(opening.lead);
          expect(opening.lead).toBe(settle(opening.lead, range));
          expect(opening.lead).toBeLessThanOrEqual(range.max);
        }
      }
    }
  });

  it("shuts and opens at any frame rate", () => {
    const open = { lead: 100, leadSpeed: 0, trail: 100, trailSpeed: 0 };
    for (const fps of [20, 60, 144]) {
      const closed = run(open, { kind: "slam", pull: 1250 }, fps);
      expect(closed.opening.lead).toBe(0);
      expect(closed.seconds).toBeLessThan(0.8);
      const goal = {
        kind: "to",
        at: 100,
        stiffness: 105,
        damping: 15.5,
      } as const;
      expect(run(shut(), goal, fps).opening.lead).toBe(100);
    }
  });
});
