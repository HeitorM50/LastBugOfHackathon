import type { ReactNode } from "react";
import type { Shape } from "../cut/shapes";
import { HalfWord } from "./Word";

/** A word cut in two that opens as the page scrolls. No dragging, no canvas. */
export function StaticCut({
  shape,
  children,
}: {
  shape: Shape;
  children: ReactNode;
}) {
  return (
    <div className="mini">
      <div className="mini-half mini-up">
        <HalfWord shape={shape} side="up" />
      </div>
      <div className="mini-paper">{children}</div>
      <div className="mini-half mini-down">
        <HalfWord shape={shape} side="down" />
      </div>
    </div>
  );
}
