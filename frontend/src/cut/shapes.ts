import type { Verdict } from "../types";
import type { Word } from "./words";

export type Tone = "home" | "unread" | Verdict;

/** What tells one result from another without looking at the color. */
export interface Shape {
  words: readonly [Word] | readonly [Word, Word];
  /** Sideways shift of the upper half, the lower half and the loose slice, in
   * hundredths of the width. */
  shift: readonly [number, number, number];
  /** How much of the lower half is a loose slice, from 0 to 1. */
  slice: number;
  /** Whether the lower half is only outlined and hatched. */
  hatched: boolean;
}

const whole: Omit<Shape, "words"> = {
  shift: [0, 0, 0],
  slice: 0,
  hatched: false,
};

export const HOME: Shape = {
  ...whole,
  words: ["PROMISE"],
  shift: [-0.7, 0.7, 0.7],
};
export const READING: Shape = { ...whole, words: ["READING"] };
export const UNREAD: Shape = {
  ...whole,
  words: ["UNREAD"],
  hatched: true,
};
export const CLOSING: Shape = { ...whole, words: ["INSTALL"] };

export const SHAPES: Record<Verdict, Shape> = {
  matches: { ...whole, words: ["MATCHES"] },
  unexplained: {
    ...whole,
    words: ["UNEXPLAINED"],
    shift: [0, 0, 4.2],
    slice: 0.42,
  },
  contradicts: { ...whole, words: ["CONTRADICTS"], shift: [-2.4, 2.4, 2.4] },
  could_not_verify: {
    ...whole,
    words: ["COULD NOT", "VERIFY"],
    hatched: true,
  },
};
