import { ACTION_LABELS, fitLabel, revealHidden } from "../report";
import type { AnalyzeResponse } from "../types";
import { MAX_STUCK_FILES } from "./Pack";

interface Props {
  report: AnalyzeResponse;
  selected: number;
  onSelect: (index: number) => void;
}

/** On small screens the code is above the list, so bring it into view. */
function showCode() {
  const code = document.querySelector(".does");
  const box = code?.getBoundingClientRect();
  if (!code || !box) return;
  if (box.top >= 0 && box.top < window.innerHeight * 0.6) return;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  code.scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" });
}

export function ActionList({ report, selected, onSelect }: Props) {
  const { actions, unchecked_files: files } = report;
  const count = actions.length;
  return (
    <>
      <h2>
        {count === 0
          ? "No actions found"
          : `${count} ${count === 1 ? "action" : "actions"} found`}
      </h2>
      {count > 0 && (
        <ul className="actions">
          {actions.map((action, index) => (
            // The list never changes order, and two findings can be identical.
            <li key={index}>
              <button
                type="button"
                aria-pressed={index === selected}
                onClick={() => {
                  onSelect(index);
                  showCode();
                }}
              >
                <strong>{ACTION_LABELS[action.type]}</strong>
                <code>
                  {revealHidden(action.file.split("/").pop() || action.file)}
                  <span className="nowrap">:{action.line}</span>
                </code>
                <span>{fitLabel(action)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {files.length === 0 && (
        <p className="unchecked">
          Files that could not be checked: none reported.
        </p>
      )}
      {files.length > 0 && files.length <= MAX_STUCK_FILES && (
        <p className="unchecked">
          {files.length === 1
            ? "1 file could not be checked. It is listed under the label."
            : `${files.length} files could not be checked. They are listed under the label.`}
        </p>
      )}
      {files.length > MAX_STUCK_FILES && (
        <details className="unchecked">
          <summary>{files.length} files could not be checked</summary>
          <ul>
            {files.map((file, index) => (
              <li key={index}>{revealHidden(file)}</li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}
