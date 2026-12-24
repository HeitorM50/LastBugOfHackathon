import type { ReactNode } from "react";
import type { Shape, Tone } from "../cut/shapes";

/** One screen, in pieces. The word and the cut stay when the screen changes. */
export interface View {
  tone: Tone;
  shape: Shape;
  lead: ReactNode;
  label: string;
  contentKey: string;
  content: ReactNode;
  above?: ReactNode;
  below?: ReactNode;
  rest?: ReactNode;
}
