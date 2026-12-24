import { useEffect, useRef, useState, type FormEvent } from "react";
import { EXAMPLES } from "../examples";
import { parseSkillLink } from "../link";
import { VERDICTS } from "../report";
import { reportHref } from "../route";
import type { Verdict } from "../types";
import { MiniPack } from "./MiniPack";
import { Pack } from "./Pack";

export const EXAMPLES_ID = "examples";

export function HomeScreen() {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const shown = EXAMPLES[0]?.report;

  useEffect(() => {
    document.title = "SkillGap: check an AI skill before you install it";
  }, []);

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
    <>
      <div className="stage home">
        <div className="lead">
          <h1>Check an AI skill before you install it.</h1>
          <p className="reason">
            Skills are instructions and scripts, often written by strangers,
            that you add to coding agents like Claude Code, Cursor or Codex.{" "}
            <strong>A skill can say one thing and do another.</strong>
          </p>
          <form onSubmit={submit} noValidate>
            <label htmlFor="link">Paste the skill's GitHub link</label>
            <div className="field">
              <input
                ref={input}
                id="link"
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
            <p
              id="link-help"
              className={error ? "help help-error" : "help"}
              role="status"
            >
              {error ??
                "You get a verdict and the exact line of code behind it. No account needed."}
            </p>
          </form>
        </div>

        <section className="side" aria-labelledby={EXAMPLES_ID}>
          <h2 id={EXAMPLES_ID} tabIndex={-1}>
            Or open a made-up example
          </h2>
          <ul className="examples">
            {EXAMPLES.map(({ link, report }) => (
              <li key={link}>
                <a href={reportHref(link)}>
                  <MiniPack verdict={report.verdict} />
                  <strong>{report.skill}</strong>
                  <span>{VERDICTS[report.verdict].title}</span>
                </a>
              </li>
            ))}
          </ul>
        </section>

        {shown && (
          <section className="showcase" aria-label="Example of a result">
            <p className="showcase-result">
              Made-up example <strong>{VERDICTS[shown.verdict].title}</strong>
            </p>
            <Pack name={shown.skill} state="open" report={shown} />
          </section>
        )}
      </div>
      <HowItWorks />
    </>
  );
}

const ORDER: Verdict[] = [
  "contradicts",
  "unexplained",
  "could_not_verify",
  "matches",
];

function HowItWorks() {
  return (
    <section className="how" aria-labelledby="how">
      <h2 id="how">A description is only a label. We look under it.</h2>
      <ol>
        <li>
          <h3>You paste a link</h3>
          <p>To a GitHub repository, or to one folder inside it.</p>
        </li>
        <li>
          <h3>SkillGap reads the files</h3>
          <p>
            It looks for downloads, commands, internet access and secrets. It
            never runs anything.
          </p>
        </li>
        <li>
          <h3>You see what doesn't match</h3>
          <p>One of four results, with the file, the line and the reason.</p>
        </li>
      </ol>
      <ul className="results" aria-label="The four results">
        {ORDER.map((verdict) => (
          <li key={verdict}>
            <MiniPack verdict={verdict} />
            <h3>{VERDICTS[verdict].title}</h3>
            <p>{VERDICTS[verdict].meaning}</p>
            <p className="results-next">{VERDICTS[verdict].nextStep}</p>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="button"
        onClick={() => {
          const link = document.getElementById("link");
          link?.focus({ preventScroll: true });
          link?.scrollIntoView({ block: "center" });
        }}
      >
        Check a skill
      </button>
    </section>
  );
}
