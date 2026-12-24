import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { CLOSING, HOME, SHAPES } from "../cut/shapes";
import { CAMPAIGN_EXAMPLE, EXAMPLES } from "../examples";
import { parseSkillLink } from "../link";
import { ACTION_LABELS, revealHidden, VERDICTS } from "../report";
import { exampleHref, reportHref } from "../route";
import { DEMO_BUTTON } from "../useDemo";
import { StaticCut } from "./StaticCut";
import type { AnalyzeResponse } from "../types";
import type { View } from "./view";

export const EXAMPLES_ID = "examples";
const LINK_ID = "link";
const shown = EXAMPLES[0]!;
const line = shown.actions[0]!;

interface Example {
  showing: boolean;
  toggle: () => void;
}

export function homeView(example: Example): View {
  return {
    tone: "home",
    shape: HOME,
    lead: (
      <>
        <h1 tabIndex={-1}>Check an AI skill before you install it.</h1>
        <p className="intro">
          Skills are instructions and scripts, often written by strangers, that
          you add to coding agents like Claude Code, Cursor or Codex.{" "}
          <strong>A skill can say one thing and do another.</strong>
        </p>
        {/* Always there, so nobody has to wait for the cut to open. */}
        <div className="gap">
          <p>
            <b>Made-up example:</b> a skill says{" "}
            <strong>“{shown.promise.quote}”</strong>
          </p>
          <p>
            SkillGap finds what its files do{" "}
            <strong className="found" data-tone={shown.verdict}>
              {ACTION_LABELS[line.type]}
            </strong>
          </p>
        </div>
      </>
    ),
    label: "Check a skill",
    contentKey: "home",
    content: <LinkForm example={example} />,
    // What the example above does not say yet: the line and the verdict.
    above: (
      <div className="demo">
        <p>
          <b>Made-up example:</b> {line.file.split("/").pop()}, line {line.line}
        </p>
        <code>{line.evidence}</code>
      </div>
    ),
    below: (
      <div className="demo">
        <p>so the verdict is</p>
        <strong className="found" data-tone={shown.verdict}>
          {VERDICTS[shown.verdict].title}
        </strong>
      </div>
    ),
  };
}

/** Public skills for people who came without a link. Each one runs a check. */
const REAL_SKILLS = [
  {
    name: "pdf",
    owner: "Anthropic",
    link: "https://github.com/anthropics/skills/tree/main/skills/pdf",
  },
  {
    name: "gh-fix-ci",
    owner: "OpenAI",
    link: "https://github.com/openai/skills/tree/main/skills/.curated/gh-fix-ci",
  },
];

const CODE = "https://github.com/HeitorM50/LastBugOfHackathon";

function LinkForm({ example }: { example: Example }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    const result = parseSkillLink(value);
    if (!result.ok) {
      setError(result.message);
      input.current?.focus();
      return;
    }
    window.location.hash = reportHref(result.link);
  }

  return (
    <form onSubmit={submit} noValidate>
      <label htmlFor={LINK_ID}>Paste the skill's GitHub link</label>
      <div className="field">
        <input
          ref={input}
          id={LINK_ID}
          type="url"
          inputMode="url"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          placeholder="github.com/owner/repo"
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            setError(null);
          }}
          aria-invalid={error !== null}
          aria-describedby="link-help"
        />
        <button type="submit">Check</button>
      </div>
      <div className="under-field">
        <p id="link-help" className={error ? "wrong" : undefined} role="status">
          {error ?? "Get a verdict and the exact line of code."}
        </p>
        <div className="example">
          <span aria-hidden="true">Made-up example:</span>
          {/* The same example in words, for who can't see the cut. */}
          <p className="sr-only">
            In the made-up example, {shown.skill} says “{shown.promise.quote}”,
            but {line.file}, line {line.line}, does {line.evidence} The verdict:{" "}
            {VERDICTS[shown.verdict].title}.
          </p>
          <button
            type="button"
            {...{ [DEMO_BUTTON]: "" }}
            aria-label={`${example.showing ? "Hide" : "Show"} the made-up example`}
            onClick={example.toggle}
          >
            {example.showing ? "Hide" : "Show"}
          </button>
          <a
            href={exampleHref(shown.skill)}
            aria-label="Full report of the made-up example"
          >
            Full report
          </a>
        </div>
      </div>
      <p className="real">
        No link at hand? Check a real skill:{" "}
        {REAL_SKILLS.map(({ name, owner, link }, index) => (
          <span key={link}>
            {index > 0 && " or "}
            <a href={reportHref(link)}>{name}</a> by {owner}
          </span>
        ))}
      </p>
    </form>
  );
}

const STEPS = [
  {
    title: "Paste a link",
    text: "To a GitHub repository, or to one folder inside it. No account needed.",
  },
  {
    title: "We read the files",
    text: "SkillGap looks for downloads, commands, internet access and secrets. It never runs anything.",
  },
  {
    title: "You see the line",
    text: "What the skill promises, what its files do, and the line where the two don't match.",
  },
];

const CAMPAIGN_SOURCE =
  "https://research.jfrog.com/post/leaderboardcoup-skills-sh-campaign-windows-infostealer/";

/** One example, as a small cut that opens its report. */
function Result({
  report,
  inCut = "",
  children,
}: {
  report: AnalyzeResponse;
  inCut?: string;
  children: ReactNode;
}) {
  return (
    <li data-tone={report.verdict}>
      {/* eslint-disable-next-line jsx-a11y/control-has-associated-label -- the title, the meaning and the name below are its text */}
      <a href={exampleHref(report.skill)}>
        <StaticCut shape={SHAPES[report.verdict]}>
          <code aria-hidden="true">{revealHidden(inCut)}</code>
        </StaticCut>
        <div className="result-text">
          <h3>{VERDICTS[report.verdict].title}</h3>
          {children}
          <p className="open-example">
            Open the example: <span>{report.skill}</span>
          </p>
        </div>
      </a>
    </li>
  );
}

export function HomeRest() {
  return (
    <>
      <section className="how" aria-labelledby="how">
        <h2 id="how">How it works</h2>
        <ol>
          {STEPS.map(({ title, text }) => (
            <li key={title}>
              <h3>{title}</h3>
              <p>{text}</p>
            </li>
          ))}
        </ol>
        <div className="how-more">
          <div>
            <h3>Who decides</h3>
            <p>
              Rules find the actions and their lines. AI (Gemini) reads what the
              skill promises and says if each action fits. Code then checks that
              every quote from the AI is really in the file, and a fixed rule
              sets the verdict.
            </p>
            <p>
              <a href={CODE} rel="noreferrer">
                Read the code and the method
              </a>
            </p>
          </div>
          <div>
            <h3>In your terminal or CI</h3>
            <p>
              The same check is a command. It ends with an error unless the
              verdict is “Matches”, so it can stop a pull request.
            </p>
            <pre>
              <code>skillgap check github.com/owner/repo</code>
            </pre>
            <p>
              <a href={`${CODE}#command-line`} rel="noreferrer">
                How to install it
              </a>
            </p>
          </div>
        </div>
      </section>

      <section className="results" aria-labelledby="campaign">
        <div className="results-head">
          <h2 id="campaign">Based on a real attack</h2>
          <p>
            In December 2026, JFrog reported{" "}
            <a href={CAMPAIGN_SOURCE} rel="noreferrer">
              LeaderboardCoup
            </a>
            : about 10,000 malicious skills that looked routine and hid their
            code in a package that came with them.
          </p>
        </div>
        <ul>
          <Result
            report={CAMPAIGN_EXAMPLE}
            inCut={CAMPAIGN_EXAMPLE.actions[0]?.evidence}
          >
            <p>
              Our made-up, harmless copy says it checks your TypeScript settings
              and always reports “ok”. The code it really runs is encoded, so
              you can't tell what it does by reading it. SkillGap shows you the
              line that runs it.
            </p>
          </Result>
        </ul>
      </section>

      <section className="results" aria-labelledby={EXAMPLES_ID}>
        <div className="results-head">
          <h2 id={EXAMPLES_ID} tabIndex={-1}>
            Four results
          </h2>
          <p>
            Each one opens an example. The skills and their code are made up.
          </p>
        </div>
        <ul>
          {EXAMPLES.map((report) => (
            <Result
              key={report.skill}
              report={report}
              inCut={
                report.verdict === "could_not_verify"
                  ? report.unchecked_files[0]
                  : report.actions[0]?.evidence
              }
            >
              <p>{VERDICTS[report.verdict].meaning}</p>
              <p>
                <strong>{VERDICTS[report.verdict].nextStep}.</strong>
              </p>
            </Result>
          ))}
        </ul>
      </section>

      <section
        className="closing"
        data-tone="closing"
        aria-label="Before you install"
      >
        <StaticCut shape={CLOSING}>
          <button
            type="button"
            onClick={() => {
              window.scrollTo({ top: 0 });
              document.getElementById(LINK_ID)?.focus({ preventScroll: true });
            }}
          >
            Check a skill first
          </button>
        </StaticCut>
        <p>SkillGap only reads the files of a skill. It never runs them.</p>
      </section>
    </>
  );
}
