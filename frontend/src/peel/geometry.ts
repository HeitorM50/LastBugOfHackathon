export interface PeelState {
  open: number; // 0 closed, 1 rolled up to the gap
  waiting: number; // 1 while one corner keeps lifting
  phase: number; // where the lifting corner is, in radians
  nudge: number; // small extra roll, in pixels
  tilt: number; // extra angle while someone pulls one side, in radians
}

export interface PackSize {
  width: number;
  height: number;
  gapTop: number;
  gapHeight: number;
}

export interface Roll {
  dir: [number, number]; // direction of the peel, across the fold
  angle: number;
  fold: number; // distance along dir where the label leaves the surface
  radius: number;
  thickness: number;
}

const OPEN_ANGLE = (3.4 * Math.PI) / 180;
const CORNER_ANGLE = 0.5;

const mix = (a: number, b: number, t: number) => a + (b - a) * t;

export const ease = (t: number) =>
  t < 0.5 ? 8 * t ** 4 : 1 - (-2 * t + 2) ** 4 / 2;

export function rollOf(state: PeelState, pack: PackSize): Roll {
  const { width, height, gapTop, gapHeight } = pack;
  const angle =
    mix(
      CORNER_ANGLE * state.waiting,
      OPEN_ANGLE,
      ease(Math.min(1, state.open * 1.6)),
    ) + state.tilt || 0.0001;
  const dir: [number, number] = [Math.sin(angle), Math.cos(angle)];

  const end = width * dir[0] + height * dir[1];
  const target = (width / 2) * dir[0] + (gapTop + gapHeight * 0.44) * dir[1];
  const lift =
    state.waiting *
    (1 - state.open) *
    (120 + 48 * Math.sin(state.phase)) *
    Math.min(1, width / 600);
  const fold = mix(end - lift + 2, target, state.open) + state.nudge;

  // The roll grows with the paper on it, but always fits in the gap.
  const maxRadius = gapHeight * 0.31;
  const core = maxRadius * 0.46;
  const thickness = Math.min(
    3,
    (maxRadius ** 2 - core ** 2) / (2 * Math.max(1, end - target)),
  );
  const rolled = Math.max(0, end - fold);
  // A little paper makes a tight curl. While waiting, the corner only lifts.
  const curl = mix(Math.min(core, 4 + rolled / 6.5), core, state.waiting);
  return {
    dir,
    angle,
    fold,
    thickness,
    radius: Math.sqrt(curl ** 2 + 2 * thickness * rolled),
  };
}

/** Where the middle of the roll is, in pixels from the top of the pack. */
export function rollY(state: PeelState, pack: PackSize): number {
  const { fold, dir } = rollOf(state, pack);
  return (fold - (pack.width / 2) * dir[0]) / dir[1];
}

/** The inverse of rollY: how open the label is with the roll at y. */
export function openAt(y: number, state: PeelState, pack: PackSize): number {
  let low = 0;
  let high = 1.5;
  for (let i = 0; i < 24; i++) {
    const open = (low + high) / 2;
    if (rollY({ ...state, open }, pack) > y) low = open;
    else high = open;
  }
  return (low + high) / 2;
}

/** How far the roll goes. Covered, it still shows, so it can be pulled again. */
export function limits({ height, gapTop, gapHeight }: PackSize) {
  return {
    uncovered: gapTop + gapHeight * 0.44,
    covered: height - gapHeight * 0.32,
  };
}

/** Past a limit, the roll follows less and less. */
export function resist(y: number, min: number, max: number): number {
  const give = (over: number) => 36 * (1 - Math.exp(-over / 110));
  if (y < min) return min - give(min - y);
  return y > max ? max + give(y - max) : y;
}

export interface Slide {
  y: number;
  speed: number; // pixels per second
}

/** One step of the roll moving by itself, after it is let go. */
export function slide(
  { y, speed }: Slide,
  seconds: number,
  min: number,
  max: number,
): Slide & { done: boolean } {
  const limit = Math.min(max, Math.max(min, y));
  const over = y - limit;
  if (over === 0) {
    const next = speed * Math.exp(-seconds / 0.26);
    return { y: y + next * seconds, speed: next, done: Math.abs(next) < 12 };
  }
  // Past the limit: brake hard, then settle on it without bouncing off.
  const next = speed * over > 0 ? speed * Math.exp(-seconds / 0.03) : 0;
  if (Math.abs(next) > 60) {
    return { y: y + next * seconds, speed: next, done: false };
  }
  const left = over * Math.exp(-seconds / 0.07);
  const done = Math.abs(left) < 0.5;
  return { y: done ? limit : limit + left, speed: 0, done };
}
