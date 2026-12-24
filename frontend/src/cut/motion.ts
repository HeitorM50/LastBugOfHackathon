/**
 * How the cut moves. Everything here is in pixels from the middle of the cut to
 * its edges, so an opening of 60 is a cut 120 pixels tall.
 */
export interface Opening {
  /** The half that is being pulled, or that leads. */
  lead: number;
  leadSpeed: number;
  /** The other half. It is heavy, so it arrives a little later. */
  trail: number;
  trailSpeed: number;
}

export interface Range {
  /** Where the content of the cut fits exactly. */
  rest: number;
  max: number;
}

export type Goal =
  | { kind: "held"; at: number }
  | { kind: "free" }
  /** Shuts faster and faster, in pixels per second squared. */
  | { kind: "slam"; pull: number }
  | { kind: "to"; at: number; stiffness: number; damping: number };

const GIVE = 30; // how far the halves can be pulled past the end, in pixels
const FRICTION = 5;
const STILL = 14; // pixels per second
const MAX_SPEED = 2600;
const MAGNET = 18; // let go this close to shut or to rest, and it goes there
const MAX_STEP = 1 / 120; // longer steps make the springs explode

export const shut = (): Opening => ({
  lead: 0,
  leadSpeed: 0,
  trail: 0,
  trailSpeed: 0,
});

export const clamp = (value: number, min: number, max: number) =>
  Math.min(max, Math.max(min, value));

/** Past the end the halves follow the pointer less and less. */
export function resist(at: number, max: number): number {
  const over = at < 0 ? at : at > max ? at - max : 0;
  if (over === 0) return at;
  // Shut is two solid pieces touching: they don't go into each other.
  if (over < 0) return 0;
  return max + GIVE * (1 - Math.exp(-over / (GIVE * 2)));
}

function spring(
  at: number,
  speed: number,
  goal: number,
  stiffness: number,
  damping: number,
  dt: number,
): [number, number] {
  const next = speed + (stiffness * (goal - at) - damping * speed) * dt;
  return [at + next * dt, next];
}

/** Where the halves should come to rest after being let go here. */
export function settle(at: number, { rest, max }: Range): number {
  if (at < MAGNET) return 0;
  if (Math.abs(at - rest) < MAGNET) return rest;
  return Math.min(at, max);
}

/**
 * Shuts it in about this many seconds, from wherever it is. It may have just
 * started to open: that speed is dropped, or a short way back takes forever.
 */
export function slamFrom(
  { lead, leadSpeed, trail, trailSpeed }: Opening,
  seconds: number,
): { opening: Opening; goal: Goal } {
  return {
    opening: {
      lead,
      leadSpeed: Math.min(leadSpeed, 0),
      trail,
      trailSpeed: Math.min(trailSpeed, 0),
    },
    goal: { kind: "slam", pull: (2 * Math.max(lead, 24)) / seconds ** 2 },
  };
}

/** One frame. `done` means nothing is moving anymore. */
export function advance(
  start: Opening,
  goal: Goal,
  range: Range,
  seconds: number,
): { opening: Opening; done: boolean } {
  let { lead, leadSpeed, trail, trailSpeed } = start;
  const steps = Math.max(1, Math.ceil(seconds / MAX_STEP));
  const dt = seconds / steps;

  for (let i = 0; i < steps; i++) {
    if (goal.kind === "held") {
      lead = resist(goal.at, range.max);
      leadSpeed = 0;
    } else if (goal.kind === "slam") {
      leadSpeed -= goal.pull * dt;
      lead = Math.max(0, lead + leadSpeed * dt);
      if (lead === 0) leadSpeed = 0;
    } else {
      const end =
        goal.kind === "to"
          ? goal.at
          : Math.abs(leadSpeed) < 160 || lead > range.max || lead < 0
            ? settle(clamp(lead, 0, range.max), range)
            : null;
      if (end === null) {
        leadSpeed = clamp(leadSpeed, -MAX_SPEED, MAX_SPEED);
        leadSpeed *= Math.exp(-FRICTION * dt);
        lead += leadSpeed * dt;
      } else {
        const [stiffness, damping] =
          goal.kind === "to" ? [goal.stiffness, goal.damping] : [190, 26];
        [lead, leadSpeed] = spring(
          lead,
          leadSpeed,
          end,
          stiffness,
          damping,
          dt,
        );
      }
      if (lead < 0) {
        // The halves meet. What is left of the speed is lost in the hit.
        lead = 0;
        leadSpeed = 0;
      }
    }
    [trail, trailSpeed] = spring(trail, trailSpeed, lead, 520, 38, dt);
    if (trail < 0) {
      trail = 0;
      trailSpeed = 0;
    }
  }

  const still =
    Math.abs(leadSpeed) < STILL &&
    Math.abs(trailSpeed) < STILL &&
    Math.abs(trail - lead) < 0.4;
  if (goal.kind === "held") {
    return { opening: { lead, leadSpeed, trail, trailSpeed }, done: still };
  }
  const end =
    goal.kind === "to"
      ? goal.at
      : goal.kind === "slam"
        ? 0
        : settle(clamp(lead, 0, range.max), range);
  if (still && Math.abs(lead - end) < 0.4) {
    return {
      opening: { lead: end, leadSpeed: 0, trail: end, trailSpeed: 0 },
      done: true,
    };
  }
  return { opening: { lead, leadSpeed, trail, trailSpeed }, done: false };
}

const DEEPEST = 64;

/**
 * The thickness of the wall as seen from the front: how many pixels of an
 * opening are the inside of the cut. What is left is paper. It grows with the
 * opening, but stops growing in very tall cuts.
 */
export function depthOf(opening: number): number {
  return DEEPEST * (1 - Math.exp((-0.24 * opening) / DEEPEST));
}

/** How far the halves have to open for content this tall to be uncovered. */
export function openingFor(content: number): number {
  let opening = content / 2;
  for (let i = 0; i < 12; i++) opening = content / 2 + depthOf(opening);
  return Math.ceil(opening);
}
