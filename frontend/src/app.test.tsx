import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexPage from "../index.html?raw";
import { HomeRest, homeView } from "./components/Home";
import {
  failedView,
  ReportRest,
  reportView,
  clock,
  waitingText,
} from "./components/Report";
import {
  advance,
  depthOf,
  openingFor,
  resist,
  settle,
  shut,
  slamFrom,
  type Goal,
  type Opening,
} from "./cut/motion";
import { SHAPES } from "./cut/shapes";
import { parseReport } from "./contract";
import { createDemo, markSeen, START_MS, STAY_MS, wasSeen } from "./demo";
import { CAMPAIGN_EXAMPLE, EXAMPLES, findExample } from "./examples";
import { FAILURES, LINK_TO_FOLDER } from "./failures";
import { parseSkillLink, skillName, versionLink } from "./link";
import {
  causeOf,
  explainVerdict,
  firstPick,
  adviceFor,
  fitLabel,
  PARTIAL,
  revealHidden,
  VERDICTS,
} from "./report";
import { exampleHref, parseRoute, reportHref } from "./route";
import type {
  Action,
  AnalyzeResponse,
  CommitOrigin,
  Source,
  Verdict,
} from "./types";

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
  ai_ran: true,
  source: null,
  ...over,
});

const html = (
  report: AnalyzeResponse,
  example = false,
  link = "https://github.com/owner/repo",
) => {
  const scene = {
    kind: "done",
    link,
    example,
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

  it("does not take a branch or a commit for the name", () => {
    expect(skillName("https://github.com/o/r/tree/main")).toBe("r");
    expect(skillName(`https://github.com/o/r/tree/${"a1".repeat(20)}`)).toBe(
      "r",
    );
  });
});

const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const source = (over: Partial<Source> = {}): Source => ({
  owner: "octo",
  repo: "kit",
  folder: "skills/tidy",
  commit: COMMIT,
  commit_origin: "repository",
  ...over,
});

describe("versionLink", () => {
  const base = `https://github.com/octo/kit/tree/${COMMIT}`;

  it.each([
    ["skills/tidy", `${base}/skills/tidy`],
    ["", base],
    ["a b/c#d?e%2F", `${base}/a%20b/c%23d%3Fe%252F`],
    ["\u00fcber/\u202egnp", `${base}/%C3%BCber/%E2%80%AEgnp`],
    ['"><img src=x>', `${base}/%22%3E%3Cimg%20src%3Dx%3E`],
  ])("leads to the folder %j at the commit", (folder, link) => {
    expect(versionLink(source({ folder }))).toBe(link);
    // The same link opens the report, and survives the address of the page.
    expect(parseSkillLink(link)).toEqual({ ok: true, link });
    expect(parseRoute(reportHref(link))).toEqual({ screen: "report", link });
  });

  it.each<Partial<Source>>([
    { owner: "octo/evil" },
    { owner: "evil.example" },
    { owner: "" },
    { repo: ".." },
    { repo: "kit.git" }, // the ending would be dropped, and lead elsewhere
    { repo: "kit@evil.example" },
    { commit: "main" },
    { commit: "" },
    { commit: COMMIT.slice(1) },
    { commit: `${COMMIT}/..` },
    { commit: COMMIT.toUpperCase() },
    { folder: "../../other" },
    { folder: "a/./b" },
    { folder: "/a" },
    { folder: "a//b" },
    { folder: "a\\b" },
    { folder: "a\nb" },
    { folder: "\ud800" },
    { folder: "x".repeat(2000) },
  ])("refuses %j", (over) => {
    expect(versionLink(source(over))).toBeNull();
  });
});

describe("the origin of the commit", () => {
  const at = (ref: string) =>
    `https://github.com/octo/kit/tree/${ref}/skills/tidy`;
  const page = (
    commit_origin: CommitOrigin | null,
    ref: string,
    verdict: Verdict = "matches",
  ) =>
    html(
      response({ verdict, source: source({ commit_origin }) }),
      false,
      at(ref),
    );
  const NOT_FOUND = "This version may not be from octo/kit.";
  const UNKNOWN = "We could not check if this version is from octo/kit.";

  it("says nothing of a commit of the repository, or of a branch", () => {
    const normal = page("repository", "main");
    expect(normal).not.toMatch(/may not be from|could not check if|fork/);
    expect(page("repository", COMMIT)).toBe(normal);
    // An older API, and a link that names no commit.
    expect(page(null, "main")).toBe(normal);
    expect(page(null, "feature")).toBe(normal);
  });

  it("warns at the top, before the promise, and explains by the name", () => {
    const text = page("not_found", COMMIT, "contradicts");
    expect(text.indexOf("Contradicts the promise")).toBeLessThan(
      text.indexOf(NOT_FOUND),
    );
    expect(text.indexOf(NOT_FOUND)).toBeLessThan(text.indexOf("Do things"));
    expect(text).toContain("It can be an older commit of another branch");
    expect(text).toContain("Do not install");
  });

  it("does not say that a commit was not found if nobody looked", () => {
    const text = page("unknown", COMMIT);
    expect(text).toContain(UNKNOWN);
    expect(text).not.toMatch(/may not be from|did not find/);
  });

  it.each([COMMIT, "0123456", "0123ABC", "v1-0-g0123456", "refs/pull/1/head"])(
    "is not fine if an older API did not check %s",
    (ref) => {
      expect(page(null, ref)).toContain(UNKNOWN);
      const older = html(response({ source: null }), false, at(ref));
      expect(older).toContain(UNKNOWN);
    },
  );

  it("is never shown for a made-up example", () => {
    const report = response({ source: source({ commit_origin: "not_found" }) });
    expect(html(report, true, at(COMMIT))).not.toMatch(/octo\/kit|fork/);
  });
});

describe("the version of a report", () => {
  it("shows the commit, linked to that folder on GitHub", () => {
    const page = html(response({ source: source() }));
    expect(page).toContain(
      `<a href="https://github.com/octo/kit/tree/${COMMIT}/skills/tidy" target="_blank" rel="noopener noreferrer">commit 0123456 on GitHub`,
    );
    expect(page).toContain("octo/kit/skills/tidy");
    expect(page).toContain("only for one version");
    expect(page).toContain("Copy report link");
    expect(page).toContain('<p class="copied" role="status"></p>');
  });

  it("comes after the verdict", () => {
    const page = html(response({ verdict: "contradicts", source: source() }));
    expect(page.indexOf("Do not install")).toBeLessThan(
      page.indexOf("commit 0123456"),
    );
  });

  it.each([null, source({ owner: "evil.example/x" })])(
    "is left out when it is not known (%#)",
    (unknown) => {
      const page = html(response({ source: unknown }));
      expect(page).toContain("Matches the promise");
      expect(page).not.toContain("Copy report link");
      expect(page).not.toContain("commit");
      expect(page).not.toContain("<a href=\"https:");
    },
  );

  it("shows hidden characters of a folder", () => {
    const page = html(response({ source: source({ folder: "a\u202eb" }) }));
    expect(page).toContain("octo/kit/a[U+202E]b");
  });

  it("is never shown for a made-up example", () => {
    for (const example of [...EXAMPLES, CAMPAIGN_EXAMPLE]) {
      expect(example.source).toBeNull();
      const page = html({ ...example, source: source() }, true);
      expect(page).not.toContain("0123456");
      expect(page).toContain("This example is made up");
      expect(page).toContain("Copy example link");
    }
  });
});

describe("the made-up examples", () => {
  it("are four, one per verdict", () => {
    expect(new Set(EXAMPLES.map((r) => r.verdict)).size).toBe(4);
    expect(EXAMPLES[0]).toMatchObject({
      skill: "markdown-kit",
      verdict: "contradicts",
      actions: [
        { type: "download_and_execute", file: "scripts/doctor.mjs", line: 8 },
      ],
    });
  });

  it("follow the contract", () => {
    for (const report of [...EXAMPLES, CAMPAIGN_EXAMPLE]) {
      expect(parseReport(report)).toEqual(report);
    }
  });

  it("have their own addresses, which no link can reach", () => {
    for (const report of [...EXAMPLES, CAMPAIGN_EXAMPLE]) {
      const route = parseRoute(exampleHref(report.skill));
      expect(route).toEqual({ screen: "example", skill: report.skill });
      expect(findExample(report.skill)).toBe(report);
      const link = `https://github.com/HeitorM50/LastBugOfHackathon/tree/main/eval/skills/${report.skill}`;
      expect(parseRoute(reportHref(link))).toEqual({ screen: "report", link });
    }
  });

  it("are the only reports marked as made up", () => {
    expect(html(EXAMPLES[0]!, true)).toContain("Made-up example");
    expect(html(EXAMPLES[0]!)).not.toContain("Made-up");
  });

  it("open in one click from the home page", () => {
    const page = renderToStaticMarkup(<HomeRest />);
    for (const report of [...EXAMPLES, CAMPAIGN_EXAMPLE]) {
      expect(page).toContain(`href="${exampleHref(report.skill)}"`);
    }
    expect(page).toContain("made-up, harmless copy");
  });

  it("only use web addresses that can't be real, or GitHub's", () => {
    const hosts = JSON.stringify([...EXAMPLES, CAMPAIGN_EXAMPLE]).matchAll(
      /https?:\/\/([\w.-]+)/g,
    );
    for (const [, host] of hosts) {
      expect(host).toMatch(/(^|\.)example\.invalid$|^api\.github\.com$/);
    }
  });

  it("does not break on a wrong address", () => {
    expect(parseRoute("#/report/%E0%A4%A")).toEqual({
      screen: "home",
      examples: false,
    });
    expect(findExample("nothing")).toBeUndefined();
  });
});

describe("waitingText", () => {
  it("shows how long it has been", () => {
    expect([0, 9, 75, 300].map(clock)).toEqual(["0:00", "0:09", "1:15", "5:00"]);
  });

  it("only says more time has passed when it has", () => {
    expect(waitingText(true, 0)).toBe(waitingText(false, 0));
    expect(waitingText(false, 5)).toContain("a minute to start");
    expect(waitingText(true, 14)).toBe(waitingText(true, 0));
    expect(waitingText(true, 59)).not.toContain("minute");
    expect(waitingText(true, 60)).toContain("more than a minute");
    expect(waitingText(true, 284)).toContain("more than three minutes");
  });
});

describe("failedView", () => {
  const page = (message?: string) => {
    const view = failedView(
      {
        kind: "failed",
        link: "https://github.com/o/r",
        failure: "not_found",
        message,
      },
      () => {},
    );
    return renderToStaticMarkup(<>{view.content}</>);
  };

  it("shows the message of the server, as text", () => {
    expect(page("No <b>folder</b>\u202e.")).toContain(
      "No &lt;b&gt;folder&lt;/b&gt;[U+202E].",
    );
  });

  it("has its own words when there is no message", () => {
    expect(page("")).toContain(FAILURES.not_found.message.slice(0, 20));
    expect(page()).toContain(FAILURES.not_found.message.slice(0, 20));
  });
});

describe("a link that is too big", () => {
  const page = (link: string, message?: string) =>
    renderToStaticMarkup(
      <>
        {
          failedView(
            { kind: "failed", link, failure: "too_large", message },
            () => {},
          ).content
        }
      </>,
    );

  it("suggests the folder of the skill, even with a message of the server", () => {
    const message = "The repository has more than 5000 files.";
    for (const link of [
      "https://github.com/o/r",
      "https://github.com/o/r/tree/main",
    ]) {
      expect(page(link)).toContain(LINK_TO_FOLDER);
      expect(page(link, message)).toContain(message);
      expect(page(link, message)).toContain(LINK_TO_FOLDER);
    }
  });

  it("does not suggest it when the link is already a folder", () => {
    const link = "https://github.com/o/r/tree/main/skills/a";
    expect(page(link)).toContain(FAILURES.too_large.message);
    expect(page(link)).not.toContain(LINK_TO_FOLDER);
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
    expect(fitLabel(action())).toBe("Not compared with the promise");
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

  it("explains that it could not verify, without accusing", () => {
    const unread: Partial<AnalyzeResponse> = {
      verdict: "could_not_verify",
      unchecked_files: ["bin/tool"],
    };
    const page = html(response(unread));
    expect(page).toContain("We could not check everything");
    expect(page).toContain("not an accusation");
    const partial = html(response({ ...unread, ai_ran: false }));
    expect(partial).toContain(PARTIAL.detail.slice(0, 30));
    expect(partial).not.toContain("not an accusation");
  });

  it("says that a check without the AI is partial, and nothing else", () => {
    const page = html(
      response({
        verdict: "could_not_verify",
        promise: { summary: "", quote: "" },
        actions: [action()],
        ai_ran: false,
      }),
    );
    expect(page).toContain(PARTIAL.notice);
    expect(page).toContain(PARTIAL.noPromise);
    expect(page).toContain("Try again later");
    expect(page).toContain("Not compared with the promise");
    expect(page).not.toContain("No promise was found");
    expect(page).not.toContain("Part of this skill");
    expect(page).not.toContain("Treat as a risk");
    expect(page).not.toContain("not fit");
  });

  it("keeps the promise that was read, when only the judging failed", () => {
    const page = html(response({ verdict: "could_not_verify", ai_ran: false }));
    expect(page).toContain("Do things");
    expect(page).toContain(PARTIAL.notice);
    expect(page).not.toContain(PARTIAL.noPromise);
  });

  it("still counts the unread files of a partial check", () => {
    const partial = { verdict: "could_not_verify", ai_ran: false } as const;
    expect(
      explainVerdict(response({ ...partial, unchecked_files: ["a", "b"] })),
    ).toContain("2 files could not be checked.");
  });

  it("does not soften a serious action found without the AI", () => {
    const report = response({
      verdict: "contradicts",
      actions: [action(), action({ type: "download_and_execute" })],
      ai_ran: false,
    });
    expect(adviceFor(report).nextStep).toBe("Do not install");
    expect(firstPick(report)).toBe(1);
    expect(html(report)).toContain(PARTIAL.notice);
  });

  it("never sends people to a list that is not there", () => {
    const empty = adviceFor(response({ verdict: "matches", actions: [] }));
    expect(empty.nextStep).not.toContain("list");
    expect(empty.detail).toContain("not a guarantee");
    expect(
      adviceFor(response({ verdict: "matches", actions: [action()] })).nextStep,
    ).toBe(VERDICTS.matches.nextStep);
  });

  it("says nothing about the AI when it ran", () => {
    for (const report of EXAMPLES) {
      expect(html(report)).not.toContain("Partial check");
    }
  });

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
      ...EXAMPLES.map((report) => html(report) + explainVerdict(report)),
      JSON.stringify(PARTIAL),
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

  it("shuts quickly even when it was just starting to open", () => {
    for (const fps of [20, 60, 144]) {
      for (const [lead, leadSpeed] of [
        [1.2, 400],
        [30, 900],
        [100, 0],
      ] as const) {
        const start = { lead, leadSpeed, trail: 0, trailSpeed: 0 };
        const slam = slamFrom(start, 0.4);
        expect(run(slam.opening, slam.goal, fps).seconds).toBeLessThan(0.8);
      }
    }
  });
});

describe("the example on the home page", () => {
  const setup = () => {
    const log: string[] = [];
    const demo = createDemo(
      { widen: () => log.push("widen"), open: () => log.push("open") },
      (showing) => log.push(showing ? "showing" : "hidden"),
      () => log.push("seen"),
    );
    return { log, demo };
  };

  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("opens by itself, stays long enough to read, and goes back", () => {
    const { log, demo } = setup();
    demo.schedule();
    vi.advanceTimersByTime(START_MS - 1);
    expect(log).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(log).toEqual(["seen", "showing", "widen"]);
    vi.advanceTimersByTime(STAY_MS - 1);
    expect(log).toHaveLength(3);
    vi.advanceTimersByTime(1);
    expect(log.slice(3)).toEqual(["hidden", "open"]);
    vi.advanceTimersByTime(60_000);
    expect(log).toHaveLength(5);
  });

  it("ends at once when someone does something", () => {
    const { log, demo } = setup();
    demo.show();
    expect(demo.interrupt()).toBe(true);
    expect(log.slice(3)).toEqual(["hidden", "open"]);
    expect(demo.interrupt()).toBe(false);
    vi.advanceTimersByTime(60_000);
    expect(log).toHaveLength(5);
  });

  it("does not start over someone who is already busy", () => {
    const { log, demo } = setup();
    demo.schedule();
    vi.advanceTimersByTime(300);
    demo.interrupt();
    vi.advanceTimersByTime(60_000);
    expect(log).toEqual(["seen"]);
  });

  it("does not run while the tab is hidden", () => {
    const { log, demo } = setup();
    demo.pause(); // opened in a background tab
    demo.schedule();
    vi.advanceTimersByTime(60_000);
    expect(log).toEqual([]);
    demo.resume();
    vi.advanceTimersByTime(START_MS + 1000);
    demo.pause();
    vi.advanceTimersByTime(60_000);
    expect(log).not.toContain("hidden");
    demo.resume();
    vi.advanceTimersByTime(STAY_MS - 1001);
    expect(log).not.toContain("hidden");
    vi.advanceTimersByTime(1);
    expect(log).toContain("hidden");
  });

  it("stays, without moving, when motion is reduced", () => {
    const { log, demo } = setup();
    demo.show(true);
    vi.advanceTimersByTime(60_000);
    demo.interrupt();
    expect(log).not.toContain("hidden");
    demo.hide();
    expect(log.at(-1)).toBe("open");
  });

  it("is remembered for the visit", () => {
    expect(wasSeen()).toBe(false);
    markSeen();
    expect(wasSeen()).toBe(true);
  });

  it("is marked as made up, on screen and for screen readers", () => {
    const view = homeView({ showing: false, toggle: () => {} });
    const above = renderToStaticMarkup(<>{view.above}</>);
    const below = renderToStaticMarkup(<>{view.below}</>);
    const form = renderToStaticMarkup(<>{view.content}</>);
    expect(above).toContain("Made-up example");
    expect(above).toContain("doctor.mjs, line 8");
    expect(below).toContain("Contradicts the promise");
    expect(form).toContain("In the made-up example, markdown-kit says");
    expect(form).toContain('aria-label="Show the made-up example"');
  });
});

describe("the first screen", () => {
  it("shows the promise and what the files do before anything moves", () => {
    for (const showing of [false, true]) {
      const { lead } = homeView({ showing, toggle: () => {} });
      const page = renderToStaticMarkup(<>{lead}</>);
      expect(page).toContain("Made-up example:");
      expect(page).toContain("“Format and tidy Markdown”");
      expect(page).toContain("Downloads and runs a program");
      expect(page).not.toContain("aria-hidden");
    }
  });
});

describe("the social preview", () => {
  it("has whole addresses", () => {
    const site = "https://skillgap-theta.vercel.app/";
    const meta = (name: string) =>
      new RegExp(`(?:property|name)="${name}"\\s+content="([^"]*)"`).exec(
        indexPage,
      )?.[1];
    expect(meta("og:url")).toBe(site);
    expect(meta("og:image")).toBe(`${site}preview.jpg`);
    expect(meta("twitter:image")).toBe(`${site}preview.jpg`);
    expect(meta("twitter:card")).toBe("summary_large_image");
  });
});
