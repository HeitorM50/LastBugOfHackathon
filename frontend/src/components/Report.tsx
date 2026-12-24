import { useEffect, useState, type ReactNode } from "react";
import { READING, SHAPES, UNREAD } from "../cut/shapes";
import { FAILURES, LINK_TO_FOLDER } from "../failures";
import { isWholeRepository, originDoubt } from "../link";
import {
  ACTION_LABELS,
  adviceFor,
  explainVerdict,
  fitLabel,
  PARTIAL,
  revealHidden,
  sentence,
  VERDICTS,
  type Choice,
} from "../report";
import { examplesHref, inputHref } from "../route";
import { OriginWarning, Version } from "./Version";
import { sceneTitle, type Scene } from "../scene";
import type { Action, AnalyzeResponse } from "../types";
import type { View } from "./view";

type Of<K extends Scene["kind"]> = Extract<Scene, { kind: K }>;

const FILES_IN_CUT = 3; // the full list is under the word
const LONG_PROMISE = 220;

function Title({ scene }: { scene: Scene }) {
  const { name, heading } = sceneTitle(scene);
  return (
    <h1 tabIndex={-1} className="skill">
      <span className="skill-name">{name}</span>
      <span className="sr-only">: </span>
      {/* On small screens the cut word is hard to read, so this is written. */}
      <span className={scene.kind === "done" ? "small-verdict" : "sr-only"}>
        {heading}
      </span>
    </h1>
  );
}

const OnlyReads = () => (
  <p>SkillGap only reads the files. It never runs them.</p>
);

// Waiting ---------------------------------------------------------------

export function waitingView(scene: Of<"waiting">, reading: boolean): View {
  return {
    tone: "home",
    shape: READING,
    lead: <Title scene={scene} />,
    label: "Reading the skill",
    contentKey: "waiting",
    content: <WaitingText key={String(reading)} reading={reading} />,
    rest: (
      <div className="rest">
        <OnlyReads />
        <p>
          <a href={inputHref}>Check another link</a>
        </p>
      </div>
    ),
  };
}

const START =
  "Checking this skill. It can take from a few seconds to a few minutes.";

/**
 * What to say after so many seconds. The API gives no progress, so this only
 * says what is true: how long it has been, and when it will end.
 */
const WAKING = [
  [
    5,
    "Waiting for our server. If nobody used it for a while, it takes about a minute to start.",
  ],
  [70, "Our server is taking longer than usual to start. Still trying."],
] as const;
const READING_FOR = [
  [15, "Still checking. Bigger skills take longer."],
  [
    60,
    "Still checking, after more than a minute. If it reaches five minutes, we stop and tell you.",
  ],
  [
    180,
    "Still checking, after more than three minutes. If it reaches five, we stop and tell you.",
  ],
] as const;

export function waitingText(reading: boolean, seconds: number): string {
  const steps = reading ? READING_FOR : WAKING;
  return steps.findLast(([from]) => seconds >= from)?.[1] ?? START;
}

/** 75 seconds is "1:15". */
export const clock = (seconds: number) =>
  `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

function WaitingText({ reading }: { reading: boolean }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const timer = setInterval(
      () => setSeconds(Math.floor((Date.now() - start) / 1000)),
      1000,
    );
    return () => clearInterval(timer);
  }, []);
  return (
    <>
      <p className="big" role="status">
        {waitingText(reading, seconds)}
      </p>
      {/* Proof that the page is alive. Not read aloud every second. */}
      <p className="elapsed" aria-hidden="true">
        {clock(seconds)}
      </p>
    </>
  );
}

// No report -------------------------------------------------------------

export function failedView(scene: Of<"failed">, retry: () => void): View {
  const { title, message, retry: canRetry } = FAILURES[scene.failure];
  return {
    tone: "unread",
    shape: UNREAD,
    lead: <Title scene={scene} />,
    label: "Why there is no report",
    contentKey: scene.failure,
    content: (
      <>
        <p className="big">
          <strong aria-hidden="true">{title}</strong>
        </p>
        <p>{revealHidden(scene.message || message)}</p>
        {scene.failure === "too_large" && isWholeRepository(scene.link) && (
          <p>{LINK_TO_FOLDER}</p>
        )}
      </>
    ),
    rest: (
      <div className="rest">
        <div>
          <p>No report was made for this link:</p>
          <p className="link">{revealHidden(scene.link)}</p>
        </div>
        <div className="choices">
          {canRetry ? (
            <button type="button" className="button" onClick={retry}>
              Try again
            </button>
          ) : (
            <a className="button" href={examplesHref}>
              See the examples
            </a>
          )}
          <a href={inputHref}>Check another link</a>
        </div>
      </div>
    ),
  };
}

// The report ------------------------------------------------------------

const sizeOf = (text: string, medium: number, small: number) =>
  text.length <= medium ? "size-l" : text.length <= small ? "size-m" : "size-s";

export function reportView(scene: Of<"done">): View {
  const { link, report, pick } = scene;
  const quote = revealHidden(report.promise.quote.trim());
  const summary = revealHidden(report.promise.summary.trim());
  const promise = quote
    ? `“${quote}”`
    : summary || (report.ai_ran ? "No promise was found" : PARTIAL.noPromise);
  const action = pick === "files" ? undefined : report.actions[pick];
  const doubt = scene.example ? null : originDoubt(report.source, link);
  return {
    tone: report.verdict,
    shape: SHAPES[report.verdict],
    lead: (
      <>
        <div>
          <Title scene={scene} />
          {scene.example && (
            <p className="note">Made-up example: skill and code</p>
          )}
          {!report.ai_ran && (
            <p className="note">
              <strong>{PARTIAL.notice}</strong>
            </p>
          )}
          {doubt && <OriginWarning {...doubt} />}
        </div>
        <PromiseText
          text={promise}
          label={
            quote
              ? "The skill says"
              : summary
                ? "Its description"
                : "Its promise"
          }
          summary={quote && summary}
        />
      </>
    ),
    label: "What its files do",
    contentKey: `${link} ${pick}`,
    content:
      pick === "files" ? (
        <UnreadFiles files={report.unchecked_files} />
      ) : action ? (
        <Line action={action} />
      ) : (
        <p className="big">
          {report.ai_ran && report.verdict === "could_not_verify"
            ? "Part of this skill could not be checked"
            : "No actions were found in the files SkillGap checked"}
        </p>
      ),
    above: (
      <>
        <p>{quote || summary ? "It says" : "Its promise"}</p>
        <strong className={sizeOf(promise, 60, 140)}>{promise}</strong>
      </>
    ),
    below: (
      <>
        <p>The verdict</p>
        <strong>{VERDICTS[report.verdict].title}</strong>
      </>
    ),
  };
}

function PromiseText({
  text,
  label,
  summary,
}: {
  text: string;
  label: string;
  summary: string; // when the text is a quote
}) {
  return (
    <div className="promise">
      <p>{label}</p>
      <Foldable text={text}>
        <blockquote className={sizeOf(text, 48, 110)}>{text}</blockquote>
      </Foldable>
      {summary && (
        <Foldable text={summary}>
          <p className="summary">{sentence(summary)}</p>
        </Foldable>
      )}
    </div>
  );
}

/** A promise can be pages long. The rest of it is one click away. */
function Foldable({ text, children }: { text: string; children: ReactNode }) {
  if (text.length <= LONG_PROMISE) return children;
  return (
    <details>
      <summary>
        <span className="closed-text">
          {text.slice(0, LONG_PROMISE).trimEnd()}… <u>Read all of it</u>
        </span>
        <span className="open-text">
          <u>Show less</u>
        </span>
      </summary>
      {children}
    </details>
  );
}

function Place({ action, short }: { action: Action; short?: boolean }) {
  const file = short
    ? action.file.split("/").pop() || action.file
    : action.file;
  return (
    <>
      {revealHidden(file)}
      <wbr />
      <span className="nowrap">:{action.line}</span>
    </>
  );
}

/** All of it comes from strangers: text only, never HTML or a link. */
function Line({ action }: { action: Action }) {
  const code = revealHidden(action.evidence);
  return (
    <>
      <div className="line-head">
        <p className="does">{ACTION_LABELS[action.type]}</p>
        <p className="place">
          <Place action={action} />
        </p>
      </div>
      <pre
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- a long excerpt scrolls, so the keyboard has to reach it
        tabIndex={0}
        role="group"
        aria-label={`Code on line ${action.line}`}
        className={sizeOf(code, 64, 240)}
      >
        <code>{code}</code>
      </pre>
      <p className="fit">
        <strong>{fitLabel(action)}.</strong>{" "}
        {action.reason?.trim() && revealHidden(sentence(action.reason))}
      </p>
    </>
  );
}

function UnreadFiles({ files }: { files: string[] }) {
  const more = files.length - FILES_IN_CUT;
  return (
    <>
      <p className="does">
        {files.length === 1
          ? "This file could not be checked"
          : "These files could not be checked"}
      </p>
      <ul className="unread">
        {files.slice(0, FILES_IN_CUT).map((file, index) => (
          <li key={index}>{revealHidden(file)}</li>
        ))}
        {more > 0 && (
          <li>
            and {more} more {more === 1 ? "file" : "files"}
          </li>
        )}
      </ul>
    </>
  );
}

/** On small screens the cut is above the list, so bring it into view. */
function showCut() {
  const stage = document.querySelector(".stage");
  const box = stage?.getBoundingClientRect();
  if (!stage || !box) return;
  if (box.top >= -box.height * 0.3 && box.top < window.innerHeight * 0.4)
    return;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  stage.scrollIntoView({
    block: "center",
    behavior: still ? "auto" : "smooth",
  });
}

export function ReportRest({
  scene,
  pick,
  onPick,
}: {
  scene: Of<"done">;
  pick: Choice;
  onPick: (pick: Choice) => void;
}) {
  const { report } = scene;
  const verdict = VERDICTS[report.verdict];
  const advice = adviceFor(report);
  return (
    <>
      <section className="decision" aria-label="Verdict and next step">
        <div>
          {/* The title already says it to screen readers. */}
          <p className="verdict" aria-hidden="true">
            {verdict.title}
          </p>
          <p className="why">{revealHidden(explainVerdict(report))}</p>
        </div>
        <div className="next-step">
          <strong>{advice.nextStep}</strong>
          <p>{advice.detail}</p>
        </div>
      </section>
      <Version
        key={scene.link}
        source={scene.example ? null : report.source}
        example={scene.example ? scene.link : null}
        doubt={scene.example ? null : originDoubt(report.source, scene.link)}
      />
      <Findings
        report={report}
        pick={pick}
        onPick={(next) => {
          onPick(next);
          showCut();
        }}
      />
      <p className="another">
        <a href={inputHref}>Check another link</a>
      </p>
    </>
  );
}

function Findings({
  report,
  pick,
  onPick,
}: {
  report: AnalyzeResponse;
  pick: Choice;
  onPick: (pick: Choice) => void;
}) {
  const { actions, unchecked_files: files } = report;
  const count = actions.length;
  return (
    <section className="findings" aria-labelledby="findings">
      <div>
        <h2 id="findings">
          {count === 0
            ? "No actions found"
            : `${count} ${count === 1 ? "action" : "actions"} found`}
        </h2>
        {count + (files.length > 0 ? 1 : 0) > 1 && (
          <p>Choose one to see its line of code in the white band.</p>
        )}
      </div>
      {count + files.length > 0 && (
        <ul className="actions">
          {actions.map((action, index) => (
            // The list never changes order, and two findings can be identical.
            <li key={index}>
              <button
                type="button"
                aria-pressed={index === pick}
                onClick={() => onPick(index)}
              >
                <strong>{ACTION_LABELS[action.type]}</strong>
                <code>
                  <Place action={action} short />
                </code>
                <span>{fitLabel(action)}</span>
              </button>
            </li>
          ))}
          {files.length > 0 && (
            <li>
              <button
                type="button"
                aria-pressed={pick === "files"}
                onClick={() => onPick("files")}
              >
                <strong>
                  {files.length === 1
                    ? "1 file could not be checked"
                    : `${files.length} files could not be checked`}
                </strong>
                <code>
                  {revealHidden(files[0]!.split("/").pop() || files[0]!)}
                </code>
                <span>Unknown</span>
              </button>
            </li>
          )}
        </ul>
      )}
      {files.length === 0 && (
        <p className="unchecked">
          Files that could not be checked: none reported.
        </p>
      )}
      {files.length > FILES_IN_CUT && (
        <details className="unchecked">
          <summary>All {files.length} files that could not be checked</summary>
          <ul>
            {files.map((file, index) => (
              <li key={index}>{revealHidden(file)}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
