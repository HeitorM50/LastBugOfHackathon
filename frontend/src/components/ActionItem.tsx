import { useId, useState } from "react";
import { ACTION_LABELS, fitLabel, revealHidden, sentence } from "../report";
import type { Action } from "../types";

export function ActionItem({ action }: { action: Action }) {
  const [open, setOpen] = useState(false);
  const codeId = useId();
  const fit =
    action.fits_promise === null ? "unknown" : action.fits_promise ? "yes" : "no";

  return (
    <li className="action">
      <h3>{ACTION_LABELS[action.type]}</h3>
      <p className={`fit fit-${fit}`}>
        <strong>{fitLabel(action)}.</strong>{" "}
        {action.reason && revealHidden(sentence(action.reason))}
      </p>
      <button
        type="button"
        className="line-button"
        aria-expanded={open}
        aria-controls={codeId}
        onClick={() => setOpen(!open)}
      >
        <span className="line-place">
          {revealHidden(action.file)}
          <span className="nowrap">:{action.line}</span>
        </span>
        <span className="line-toggle">{open ? "Hide code" : "Show code"}</span>
      </button>
      <pre id={codeId} hidden={!open}>
        <code>{revealHidden(action.evidence)}</code>
      </pre>
    </li>
  );
}
