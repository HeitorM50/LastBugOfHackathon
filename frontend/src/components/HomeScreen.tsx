import { useEffect, useRef, useState, type FormEvent } from "react";
import { EXAMPLES } from "../examples";
import { parseSkillLink } from "../link";
import { VERDICTS } from "../report";
import { reportHref } from "../route";
import { MiniPack } from "./MiniPack";
import { Pack } from "./Pack";

export const EXAMPLES_ID = "examples";

export function HomeScreen() {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const shown = EXAMPLES[0]?.report;

  useEffect(() => {
    document.title = "SkillGap: look under the label";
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
    <div className="stage home">
      <div className="lead">
        <h1>Look under the label.</h1>
        <p className="reason">
          A skill's description is only its label. SkillGap reads the files
          under it and shows the exact line where they don't match.
        </p>
        <form onSubmit={submit} noValidate>
          <label htmlFor="link">GitHub link</label>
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
            {error ?? "A repository or a folder inside it. No account needed."}
          </p>
        </form>
      </div>

      <section className="side" aria-labelledby={EXAMPLES_ID}>
        <h2 id={EXAMPLES_ID} tabIndex={-1}>
          Or peel a made-up example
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
        <Pack
          name={`${shown.skill}, a made-up example`}
          state="open"
          report={shown}
          followPointer
        />
      )}
    </div>
  );
}
