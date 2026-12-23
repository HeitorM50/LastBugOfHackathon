import type { Verdict } from "../types";

// Left piece: what the skill says. Right piece: what it does. The shape carries
// the verdict, so it still reads without color. Always next to the verdict text.
const SAYS = "M0 0H44V20H58V44H44V64H0Z";
const DOES: Record<Verdict, string> = {
  // The two join.
  matches: "M47 0H124V64H47V47H61V17H47Z",
  // They join, but there is one piece left over.
  unexplained: "M47 0H102V64H47V47H61V17H47Z M108 14H124V50H108Z",
  // Both push outwards, so they can't join.
  contradicts: "M124 0H80V20H66V44H80V64H124Z",
  // The other piece is unknown.
  could_not_verify: "M50 2H122V62H50V50H64V14H50Z",
};

interface Props {
  verdict: Verdict;
  labels?: boolean;
}

export function Pieces({ verdict, labels = false }: Props) {
  return (
    <svg className={`pieces pieces-${verdict}`} viewBox="0 0 124 64" aria-hidden="true">
      <path className="piece-says" d={SAYS} />
      <path className="piece-does" d={DOES[verdict]} />
      {labels && (
        <>
          <text className="label-says" x="5" y="36">
            Says
          </text>
          <text className="label-does" x={verdict === "unexplained" ? 65 : verdict === "contradicts" ? 85 : 78} y="36">
            Does
          </text>
        </>
      )}
    </svg>
  );
}
