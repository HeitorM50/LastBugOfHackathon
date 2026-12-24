import { useRef, useState, type FormEvent } from "react";
import { CLOSING, HOME, SHAPES } from "../cut/shapes";
import { EXAMPLES } from "../examples";
import { parseSkillLink } from "../link";
import { revealHidden, VERDICTS } from "../report";
import { exampleHref, reportHref } from "../route";
import { DEMO_BUTTON } from "../useDemo";
import { StaticCut } from "./StaticCut";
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
      </>
    ),
    label: "Check a skill",
    contentKey: "home",
    content: <LinkForm example={example} />,
    above: (
      <div className="demo">
        <p>
          <b>Made-up example:</b> {shown.skill} says
        </p>
        <strong>“{shown.promise.quote}”</strong>
      </div>
    ),
    below: (
      <div className="demo">
        <p>
          but {line.file}, line {line.line}, does
        </p>
        <code>{line.evidence}</code>
        <strong className="found" data-tone={shown.verdict}>
          {VERDICTS[shown.verdict].title}
        </strong>
      </div>
    ),
  };
}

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
            A made-up example: {shown.skill} says “{shown.promise.quote}”, but{" "}
            {line.file}, line {line.line}, does {line.evidence} The verdict:{" "}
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
          {EXAMPLES.map((report) => {
            const { title, meaning, nextStep } = VERDICTS[report.verdict];
            const line = report.actions[0];
            const unread = report.unchecked_files[0];
            return (
              <li key={report.skill} data-tone={report.verdict}>
                {/* eslint-disable-next-line jsx-a11y/control-has-associated-label -- the title, the meaning and the name below are its text */}
                <a href={exampleHref(report.skill)}>
                  <StaticCut shape={SHAPES[report.verdict]}>
                    <code aria-hidden="true">
                      {report.verdict === "could_not_verify" && unread
                        ? unread
                        : line && revealHidden(line.evidence)}
                    </code>
                  </StaticCut>
                  <div className="result-text">
                    <h3>{title}</h3>
                    <p>{meaning}</p>
                    <p>
                      <strong>{nextStep}.</strong>
                    </p>
                    <p className="open-example">
                      Open the example: <span>{report.skill}</span>
                    </p>
                  </div>
                </a>
              </li>
            );
          })}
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
