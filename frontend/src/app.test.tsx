import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { analyze, AnalyzeError } from "./analyze";
import { ActionList } from "./components/ActionList";
import { Pack } from "./components/Pack";
import { EXAMPLES } from "./examples";
import { FAILURES } from "./failures";
import { parseSkillLink, skillName } from "./link";
import { limits, openAt, resist, rollOf, rollY, slide } from "./peel/geometry";
import {
  causeOf,
  explainVerdict,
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

const html = (report: AnalyzeResponse) =>
  renderToStaticMarkup(
    <>
      <ActionList report={report} selected={0} onSelect={() => {}} />
      <Pack name={report.skill} state="open" report={report} />
    </>,
  );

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
      expect(page).toContain("No actions were found");
      expect(page).toContain("none reported");
    },
  );

  it("lists every unchecked file when there are too many for the label", () => {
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

describe("rollOf", () => {
  const still = { phase: 0, nudge: 0, waiting: 0, tilt: 0 };
  const pack = { width: 756, height: 780, gapTop: 300, gapHeight: 178 };

  it("covers everything when closed", () => {
    const roll = rollOf({ ...still, open: 0 }, pack);
    const corner = pack.width * roll.dir[0] + pack.height * roll.dir[1];
    expect(roll.fold).toBeGreaterThan(corner);
  });

  it("stops inside the gap when open, however long the text is", () => {
    for (const height of [480, 780, 4000]) {
      const roll = rollOf({ ...still, open: 1 }, { ...pack, height });
      const middle = (roll.fold - (pack.width / 2) * roll.dir[0]) / roll.dir[1];
      expect(middle - roll.radius).toBeGreaterThan(pack.gapTop);
      expect(middle + roll.radius).toBeLessThan(pack.gapTop + pack.gapHeight);
    }
  });
});

describe("dragging", () => {
  const pack = { width: 756, height: 780, gapTop: 300, gapHeight: 178 };
  const { uncovered, covered } = limits(pack);

  it("puts the roll exactly where the pointer is", () => {
    for (const waiting of [0, 0.5, 1]) {
      for (const tilt of [-0.022, 0, 0.022]) {
        const state = { open: 0, waiting, tilt, phase: 0, nudge: 0 };
        for (let y = uncovered - 30; y <= covered; y += 25) {
          const open = openAt(y, state, pack);
          expect(rollY({ ...state, open }, pack)).toBeCloseTo(y, 1);
        }
      }
    }
  });

  it("keeps the roll inside the label when covered, so it can be pulled", () => {
    for (const height of [480, 780, 2400]) {
      const range = limits({ ...pack, height });
      expect(range.covered).toBeLessThan(height);
      expect(range.covered).toBeGreaterThan(range.uncovered);
    }
  });

  it("follows less past a limit", () => {
    expect(resist(500, uncovered, covered)).toBe(500);
    expect(resist(covered + 500, uncovered, covered)).toBeLessThan(
      covered + 37,
    );
    expect(resist(-500, uncovered, covered)).toBeGreaterThan(uncovered - 37);
  });

  it("always comes to rest between the limits", () => {
    for (const fps of [20, 60, 144]) {
      for (const speed of [-2600, -300, 0, 300, 2600]) {
        for (const y of [uncovered - 36, 560, covered + 36]) {
          let now = { y, speed, done: false };
          let steps = 0;
          while (!now.done && steps++ < fps * 3) {
            now = slide(now, 1 / fps, uncovered, covered);
          }
          expect(now.done).toBe(true);
          expect(now.y).toBeGreaterThanOrEqual(uncovered);
          expect(now.y).toBeLessThanOrEqual(covered);
        }
      }
    }
  });
});
