import type { Verdict } from "../types";

/** The four results, small. The shape tells them apart, not only the color. */
export function MiniPack({ verdict }: { verdict: Verdict }) {
  return (
    <span className={`mini mini-${verdict}`} aria-hidden="true">
      <span className="mini-under" />
      <span className="mini-label" />
      <span className="mini-roll" />
    </span>
  );
}
