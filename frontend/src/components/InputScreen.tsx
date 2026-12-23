import { useEffect, useRef, useState, type FormEvent } from "react";
import { parseSkillLink } from "../link";
import { examplesHref, reportHref } from "../route";

export function InputScreen() {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    document.title = "SkillGap: does this skill do what it says?";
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
    <div className="input-screen wrap">
      <h1>Does this skill do what it says?</h1>
      <p className="lead">
        Paste the GitHub link of an agent skill. SkillGap compares what it
        promises with what its files do, and shows the exact line where they
        don't match.
      </p>

      <form className="check-form" onSubmit={submit} noValidate>
        <label htmlFor="link">GitHub link</label>
        <div className="check-row">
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
        <p id="link-help" className={error ? "help error" : "help"} role="status">
          {error ?? "A repository or a folder inside it. No account needed."}
        </p>
      </form>

      <section className="gap" aria-labelledby="gap-title">
        <h2 id="gap-title">
          A made-up example. <a href={examplesHref}>See all four results</a>
        </h2>
        <div className="gap-pieces">
          <div className="gap-says">
            <h3>The skill says</h3>
            <p>Format and tidy Markdown</p>
          </div>
          <div className="gap-does">
            <h3>
              Its file does, on <span className="nowrap">line 8</span>
            </h3>
            <p>Downloads and runs a program</p>
          </div>
        </div>
      </section>
    </div>
  );
}
