export interface PeelState {
  open: number; // 0 closed, 1 rolled up to the gap
  waiting: number; // 1 while one corner keeps lifting
  phase: number; // where the lifting corner is, in radians
  nudge: number; // small extra roll, in pixels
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
    ) || 0.0001;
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
  return {
    dir,
    angle,
    fold,
    thickness,
    radius: Math.sqrt(core ** 2 + 2 * thickness * rolled),
  };
}
