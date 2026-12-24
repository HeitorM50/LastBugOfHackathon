import { useEffect, useLayoutEffect, useRef } from "react";
import { createPeel, type LabelState, type Peel } from "../peel/peel";
import { ACTION_LABELS, fitLabel, revealHidden, sentence } from "../report";
import type { Action, AnalyzeResponse } from "../types";

interface Props {
  name: string;
  state: LabelState;
  report?: AnalyzeResponse;
  /** The action shown under the label. */
  selected?: number;
  /** Goes up every time someone chooses an action. */
  picks?: number;
  /** What the lower half of the closed label says. */
  inside?: { title: string; text: string };
}

const HINT_DELAY_MS = 2600;
const NOT_PRINTED = {
  title: "What's inside?",
  text: "Not printed on the label.",
};
// More than these would bury the code. The full list is next to the label.
export const MAX_STUCK_FILES = 3;

function sizeOf(text: string) {
  if (text.length <= 28) return "size-l";
  return text.length <= 60 ? "size-m" : "size-s";
}

/**
 * The label and what is under it. All of it is real text, and all of it comes
 * from strangers: render it as text only, never as HTML or as a link.
 */
export function Pack({
  name,
  state,
  report,
  selected = 0,
  picks = 0,
  inside = NOT_PRINTED,
}: Props) {
  const pack = useRef<HTMLDivElement>(null);
  const drawing = useRef<HTMLDivElement>(null);
  const grip = useRef<HTMLDivElement>(null);
  const peel = useRef<Peel | null>(null);
  const first = useRef(state);

  useLayoutEffect(() => {
    if (!pack.current || !drawing.current || !grip.current) return;
    const created = createPeel(
      pack.current,
      drawing.current,
      grip.current,
      first.current,
    );
    peel.current = created;
    return () => {
      created.destroy();
      peel.current = null;
    };
  }, []);

  useEffect(() => {
    void peel.current?.show(state);
  }, [state]);

  useEffect(() => {
    peel.current?.refresh();
  }, [name, report, inside]);

  // Choosing an action uncovers its code, with a short tug if it was in view.
  const shownPick = useRef(picks);
  useEffect(() => {
    if (shownPick.current === picks) return;
    shownPick.current = picks;
    peel.current?.reveal();
    peel.current?.nudge(-16);
    const timer = setTimeout(() => peel.current?.nudge(0), 160);
    return () => clearTimeout(timer);
  }, [picks]);

  // Once, after the label settles: a small drop that says "this moves".
  useEffect(() => {
    if (state !== "open") return;
    let back: ReturnType<typeof setTimeout>;
    const timer = setTimeout(() => {
      peel.current?.nudge(30);
      back = setTimeout(() => peel.current?.nudge(0), 260);
    }, HINT_DELAY_MS);
    return () => {
      clearTimeout(timer);
      clearTimeout(back);
    };
  }, [state]);

  return (
    <div ref={pack} className={`pack pack-${report?.verdict ?? "closed"}`}>
      <div className="under" />
      <div className="label" aria-hidden="true">
        <div className="label-inside">
          <p>{inside.title}</p>
          <span>{inside.text}</span>
        </div>
      </div>
      <section className="says" aria-label="What the skill says">
        {report ? (
          <PromiseText name={name} report={report} />
        ) : (
          <Sealed name={name} />
        )}
      </section>
      <div className="gap" />
      <section
        className="does"
        aria-label="What the skill does"
        aria-live="polite"
      >
        {report && <Under report={report} action={report.actions[selected]} />}
      </section>
      <div ref={drawing} className="drawing" aria-hidden="true" />
      <div
        ref={grip}
        className="grip"
        hidden={state !== "open"}
        role="slider"
        tabIndex={0}
        aria-label="Pull the label"
        aria-orientation="vertical"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={0}
      >
        <span className="grip-hint" aria-hidden="true">
          <svg viewBox="0 0 16 24" width="16" height="24">
            <path d="M3 9l5-6 5 6M3 15l5 6 5-6" />
          </svg>
          Drag
        </span>
      </div>
    </div>
  );
}

function Sealed({ name }: { name: string }) {
  return (
    <>
      <p className="caption">On the label</p>
      <p className={`print ${sizeOf(name)}`}>{name}</p>
    </>
  );
}

function PromiseText({
  name,
  report,
}: {
  name: string;
  report: AnalyzeResponse;
}) {
  const quote = revealHidden(report.promise.quote.trim());
  const words = quote
    ? `“${quote}”`
    : revealHidden(report.promise.summary.trim()) || "No promise was found";
  return (
    <>
      <p className="label-name">{name}</p>
      {quote && <p className="caption">The skill says</p>}
      <blockquote className={`print ${sizeOf(words)}`}>{words}</blockquote>
    </>
  );
}

function Under({
  report,
  action,
}: {
  report: AnalyzeResponse;
  action?: Action;
}) {
  const files = report.unchecked_files;
  const more = files.length - MAX_STUCK_FILES;
  return (
    <>
      <p className="caption">What its code does</p>
      {action ? (
        <>
          <h2>{ACTION_LABELS[action.type]}</h2>
          <p className="place">
            {revealHidden(action.file)}
            <wbr />
            <span className="nowrap">:{action.line}</span>
          </p>
          <pre
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a long excerpt scrolls, so the keyboard has to reach it
            tabIndex={0}
            role="group"
            aria-label={`Code on line ${action.line}`}
          >
            <code>{revealHidden(action.evidence)}</code>
          </pre>
          <p className="fit">
            <strong>{fitLabel(action)}.</strong>{" "}
            {action.reason?.trim() && revealHidden(sentence(action.reason))}
          </p>
        </>
      ) : (
        <h2>No actions were found in the files SkillGap checked</h2>
      )}
      {files.length > 0 && (
        <ul className="stuck">
          {files.slice(0, MAX_STUCK_FILES).map((file, index) => (
            <li key={index}>
              {revealHidden(file)} <em>could not be checked</em>
            </li>
          ))}
          {more > 0 && (
            <li>
              <em>
                and {more} more {more === 1 ? "file" : "files"}
              </em>
            </li>
          )}
        </ul>
      )}
    </>
  );
}
