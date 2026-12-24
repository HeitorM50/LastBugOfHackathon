import { listenForDrag } from "./drag";
import {
  advance,
  clamp,
  depthOf,
  openingFor,
  resist,
  shut as shutOpening,
  slamFrom,
  type Goal,
  type Opening,
} from "./motion";
import type { Shape, Tone } from "./shapes";
import type { RGB, Wall } from "./webgl";

export interface Cut {
  /** Takes the size of the new content. Call it right after changing it. */
  refresh(next: { tone: Tone; shape: Shape; busy: boolean }): void;
  /** Shuts the cut. Resolves when both halves touch. */
  shut(quick?: boolean): Promise<void>;
  /** Opens the cut to its content. */
  open(): void;
  /** Opens it all the way, to show what is above and below the content. */
  widen(): void;
  /** A small pull that says "this moves". */
  nudge(): void;
  destroy(): void;
}

const OPENING: Goal = { kind: "to", at: 0, stiffness: 105, damping: 15.5 };
const STUCK_MS = 1500;
const SLOW_FRAME_MS = 30;
const THINNEST = 0.14; // how flat a half can get, compared to rest
const EDGE = 12; // paper left around the texts that a wide cut shows

const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

function readColor(name: string): RGB {
  const hex = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  const value = Number.parseInt(hex.slice(1), 16);
  return [(value >> 16) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255];
}

/**
 * Moves the two halves of the word. The halves are real elements, drawn flat.
 * When the browser can, a canvas over them draws the same thing with depth and
 * light, and follows the same numbers.
 */
export function createCut(stage: HTMLElement): Cut {
  const find = (selector: string) =>
    stage.querySelector<HTMLElement>(selector)!;
  const upper = find(".half-up");
  const lower = find(".half-down");
  const content = find(".content");
  const upperInside = find(".inside-up");
  const lowerInside = find(".inside-down");
  const upperHandle = find(".handle-up");
  const lowerHandle = find(".handle-down");
  const slider = find("[role=slider]");

  let opening: Opening = shutOpening();
  let leader: "up" | "down" = "down";
  let goal: Goal | null = null;
  let range = { rest: 60, max: 120 };
  let half = 100;
  let width = 0;
  let stageHeight = 0;
  let current: { tone: Tone; shape: Shape; busy: boolean } | null = null;

  let light = 0.5; // 0 is the left edge, 1 is the right edge
  let lightSpeed = 0;
  let lightGoal = 0.5;
  let flash = 0;
  let slide = 0; // the stage glides to its new place after a change of screen
  let anchor: number | null = null; // where the cut was before that change
  let clock = 0;

  let wall: Wall | null = null;
  let canvas: HTMLCanvasElement | null = null;
  let quality = 1;
  let slowFrames = 0;
  let visible = true;
  let frame = 0;
  let last = 0;
  let whenShut: (() => void)[] = [];
  let gone = false;
  // Pressed while it was going back to rest. Without a pull, it still goes.
  let settling = false;

  function measure() {
    width = stage.clientWidth;
    half = upper.offsetHeight;
    const rest = openingFor(content.offsetHeight);
    // Wide enough for the texts above and below, without flattening the word.
    const extra = Math.max(
      ...[...stage.querySelectorAll<HTMLElement>(".more")].map(
        (more) => more.offsetHeight + EDGE,
      ),
      0,
    );
    const max = clamp(
      openingFor(content.offsetHeight + extra * 2),
      rest + half * 0.6,
      rest + half * (1 - THINNEST),
    );
    const wasAtRest = Math.abs(opening.lead - range.rest) < 1;
    const wasWide = Math.abs(opening.lead - range.max) < 1;
    const goingWide = goal?.kind === "to" && goal.at === range.max;
    range = { rest, max };
    stageHeight = Math.round(half * 2 + rest * 2);
    stage.style.height = `${stageHeight}px`;
    if (goal === null && (wasAtRest || wasWide)) {
      const at = wasWide ? max : rest;
      opening = { ...opening, lead: at, trail: at };
    }
    if (goal?.kind === "to" && goal.at !== 0) {
      goal = { ...goal, at: goingWide ? max : rest };
    }
    opening.lead = Math.min(opening.lead, max);
    opening.trail = Math.min(opening.trail, max);
    fitWall();
  }

  function fitWall() {
    if (!wall || !current || width === 0) return;
    const { shape } = current;
    const scale = Math.min(window.devicePixelRatio || 1, 2) * quality;
    wall.resize({
      width,
      stage: stageHeight,
      half,
      rest: range.rest,
      scale,
      drawn: { words: shape.words, margin: marginFor(shape) },
    });
    wall.look({
      plate: readColor("--tone-plate"),
      ink: readColor("--tone-ink"),
      deep: readColor("--tone-deep"),
      slice: shape.slice,
      hatch: shape.hatched ? 1 : 0,
    });
  }

  const marginFor = (shape: Shape) =>
    width * 0.012 + Math.max(...shape.shift.map(Math.abs)) * width * 0.0045;

  /** Everything from the cut down moves together. */
  function ride(by: number) {
    const transform = by === 0 ? "" : `translateY(${by}px)`;
    let element: Element | null = stage;
    while (element instanceof HTMLElement) {
      element.style.transform = transform;
      element = element.nextElementSibling;
    }
  }

  function render() {
    const up = leader === "up" ? opening.lead : opening.trail;
    const down = leader === "down" ? opening.lead : opening.trail;
    const middle = stageHeight / 2;
    upper.style.transform = `scaleY(${(middle - up) / half})`;
    lower.style.transform = `scaleY(${(middle - down) / half})`;
    upperInside.style.transform = `translateY(${middle - up}px) scaleY(${depthOf(up)})`;
    lowerInside.style.transform = `translateY(${middle + down - depthOf(down)}px) scaleY(${depthOf(down)})`;
    // The handles are notches of paper that reach up through the thickness.
    upperHandle.style.transform = `translateY(${middle - up + depthOf(up)}px)`;
    lowerHandle.style.transform = `translateY(${middle + down - depthOf(down)}px)`;
    ride(slide);

    const percent = Math.round(clamp(opening.lead / range.max, 0, 1) * 100);
    slider.setAttribute("aria-valuenow", String(percent));
    slider.setAttribute(
      "aria-valuetext",
      percent === 0
        ? "Shut"
        : opening.lead < range.rest - 2
          ? `${percent}% open`
          : percent > 97
            ? "Wide open"
            : "Open",
    );
    stage.toggleAttribute("data-shut", opening.lead < 4);

    if (wall && current) {
      const open = clamp(opening.lead / range.rest, 0, 1.4);
      const [a, b, c] = current.shape.shift;
      // The home word only comes apart as it opens. A verdict stays as it is.
      const part = current.tone === "home" ? open : 1;
      const unit = (width / 100) * part;
      wall.draw({
        up,
        down,
        light: light * width,
        shift: [a * unit, b * unit, c * unit],
        flash,
      });
    }
  }

  function tick(now: number) {
    frame = 0;
    const seconds = Math.min(0.05, last ? (now - last) / 1000 : 1 / 60);
    if (last) watchSpeed(now - last);
    last = now;
    clock += seconds;
    let moving = false;

    if (goal) {
      const was = opening.lead;
      const next = advance(opening, goal, range, seconds);
      opening = next.opening;
      if (goal.kind === "slam" && was > 0 && opening.lead === 0) flash = 1;
      if (next.done && goal.kind !== "held") {
        goal = null;
        if (opening.lead === 0) finishShut();
      } else if (!next.done) moving = true;
    }
    if (flash > 0) {
      flash = flash < 0.01 ? 0 : flash * Math.exp(-6 * seconds);
      moving = true;
    }
    if (slide !== 0) {
      slide = Math.abs(slide) < 0.3 ? 0 : slide * Math.exp(-7 * seconds);
      moving = true;
    }
    const sweeping = current?.busy && !calm.matches;
    if (sweeping) lightGoal = 0.5 + 0.44 * Math.sin(clock * 1.9);
    lightSpeed += (60 * (lightGoal - light) - 15 * lightSpeed) * seconds;
    light += lightSpeed * seconds;
    if (Math.abs(lightGoal - light) > 0.001 || Math.abs(lightSpeed) > 0.004) {
      moving = true;
    }

    render();
    if ((moving || sweeping) && visible) ask();
    else last = 0;
  }

  function ask() {
    if (!frame && !gone) frame = requestAnimationFrame(tick);
  }

  /** Slow device: fewer pixels first, then the flat version. */
  function watchSpeed(milliseconds: number) {
    if (!wall || milliseconds > 250) return;
    slowFrames = clamp(
      slowFrames + (milliseconds > SLOW_FRAME_MS ? 1 : -0.5),
      0,
      12,
    );
    if (slowFrames < 12) return;
    slowFrames = 0;
    if (quality > 0.5) {
      quality -= 0.25;
      fitWall();
    } else flatten();
  }

  function remember() {
    const box = stage.getBoundingClientRect();
    anchor = visible && box.height > 0 ? box.top + box.height / 2 : null;
  }

  function finishShut() {
    const waiting = whenShut;
    whenShut = [];
    remember();
    for (const resolve of waiting) resolve();
  }

  /** Goes straight to the end. For reduced motion and hidden tabs. */
  function jump() {
    if (goal?.kind === "held") return;
    const end = goal?.kind === "to" ? goal.at : goal ? 0 : opening.lead;
    opening = { lead: end, leadSpeed: 0, trail: end, trailSpeed: 0 };
    goal = null;
    slide = 0;
    flash = 0;
    render();
    if (end === 0) finishShut();
  }

  function go(next: Goal) {
    // While it shuts for a new screen, nothing else may move it.
    if (whenShut.length > 0 && next.kind !== "slam") return;
    goal = next;
    if (calm.matches || document.hidden || !visible) jump();
    else ask();
  }

  const openTo = (at: number) => go({ ...OPENING, at } as Goal);

  function flatten() {
    wall?.destroy();
    wall = null;
    canvas?.remove();
    canvas = null;
    stage.removeAttribute("data-lit");
    render();
  }

  // The light arrives after the page: the flat halves are already there.
  async function lightUp() {
    try {
      const { createWall, PAD } = await import("./webgl");
      if (gone) return;
      const element = document.createElement("canvas");
      element.className = "wall";
      element.setAttribute("aria-hidden", "true");
      element.style.top = `${-PAD}px`;
      element.style.height = `calc(100% + ${PAD * 2}px)`;
      wall = createWall(element);
      canvas = element;
      element.addEventListener("webglcontextlost", () => {
        if (canvas === element) flatten();
      });
      fitWall();
      render();
      upper.before(element);
      stage.toggleAttribute("data-lit", true);
    } catch {
      if (!gone) flatten();
    }
  }

  const stopDrag = listenForDrag(stage, slider, {
    grab(side) {
      if (goal?.kind === "slam") return null;
      settling =
        goal?.kind === "to" &&
        goal.at === range.rest &&
        opening.lead > range.rest + 2;
      const at =
        (side === "up") === (leader === "up") ? opening.lead : opening.trail;
      if (side !== leader) {
        leader = side;
        opening = {
          lead: opening.trail,
          leadSpeed: opening.trailSpeed,
          trail: opening.lead,
          trailSpeed: opening.leadSpeed,
        };
      }
      goal = { kind: "held", at };
      return at;
    },
    move(at) {
      settling = false;
      goal = { kind: "held", at };
      opening.lead = resist(at, range.max);
      if (calm.matches) opening.trail = opening.lead;
      ask();
    },
    release(speed) {
      if (settling) {
        openTo(range.rest);
        return;
      }
      goal = { kind: "free" };
      opening.leadSpeed = calm.matches ? 0 : speed;
      if (calm.matches) {
        opening.lead = clamp(opening.lead, 0, range.max);
        opening.trail = opening.lead;
        goal = null;
        render();
      } else ask();
    },
    toggle() {
      if (settling) return;
      openTo(opening.lead > range.rest * 0.5 ? 0 : range.rest);
    },
    step(by) {
      settling = false;
      const from = goal?.kind === "to" ? goal.at : opening.lead;
      openTo(clamp(from + (range.max * by) / 100, 0, range.max));
    },
  });

  // The light follows a mouse. Touch has no pointer to follow.
  function follow(event: PointerEvent) {
    if (event.pointerType === "touch" || calm.matches || current?.busy) return;
    if (!wall || !visible) return;
    lightGoal = clamp(event.clientX / Math.max(width, 1), 0.04, 0.96);
    ask();
  }

  // Never leave the keyboard on something the halves are covering.
  function uncover(event: FocusEvent) {
    if (content.contains(event.target as Node) && goal?.kind !== "slam") {
      if (opening.lead < range.rest - 2 && goal?.kind !== "to") {
        openTo(range.rest);
      }
    }
  }

  function hide() {
    if (document.hidden) jump();
    else ask();
  }

  let knownWidth = 0;
  const sizes = new ResizeObserver(() => {
    if (!current) return;
    const before = `${width} ${half} ${range.rest}`;
    measure();
    if (`${width} ${half} ${range.rest}` === before && knownWidth) return;
    knownWidth = width;
    render();
  });
  sizes.observe(stage);
  sizes.observe(content);
  sizes.observe(upper);
  const views = new IntersectionObserver(([entry]) => {
    visible = entry?.isIntersecting ?? true;
    if (visible) ask();
    else jump();
  });
  views.observe(stage);

  window.addEventListener("pointermove", follow, { passive: true });
  document.addEventListener("visibilitychange", hide);
  content.addEventListener("focusin", uncover);
  void lightUp();
  // The first sizes were taken with another font.
  void document.fonts?.ready.then(() => {
    if (gone || !current) return;
    measure();
    render();
  });

  return {
    refresh(next) {
      current = next;
      document.documentElement.dataset.tone = next.tone;
      const theme = document.querySelector<HTMLMetaElement>(
        "meta[name=theme-color]",
      );
      if (theme) {
        theme.content = getComputedStyle(document.documentElement)
          .getPropertyValue("--tone-plate")
          .trim();
      }
      if (!next.busy) lightGoal = 0.5;
      measure();
      slide = 0;
      ride(0);
      if (anchor !== null && !calm.matches) {
        const box = stage.getBoundingClientRect();
        const by = anchor - (box.top + box.height / 2);
        // A long way would only hide the text it passes over.
        slide = Math.abs(by) < window.innerHeight * 0.4 ? by : 0;
      }
      anchor = null;
      render();
    },
    shut(quick = false) {
      if (opening.lead < 1 && opening.trail < 1) {
        opening = shutOpening();
        goal = null;
        remember();
        return Promise.resolve();
      }
      return new Promise((resolve) => {
        whenShut.push(resolve);
        const slam = slamFrom(opening, quick ? 0.2 : 0.4);
        opening = slam.opening;
        go(slam.goal);
        // A window behind another one gets no frames.
        setTimeout(() => {
          if (whenShut.includes(resolve)) jump();
        }, STUCK_MS);
      });
    },
    open() {
      openTo(range.rest);
    },
    widen() {
      go({ kind: "to", at: range.max, stiffness: 34, damping: 11 });
    },
    nudge() {
      if (goal || calm.matches || Math.abs(opening.lead - range.rest) > 1)
        return;
      opening.leadSpeed = 420;
      openTo(range.rest);
    },
    destroy() {
      gone = true;
      cancelAnimationFrame(frame);
      stopDrag();
      sizes.disconnect();
      views.disconnect();
      window.removeEventListener("pointermove", follow);
      document.removeEventListener("visibilitychange", hide);
      content.removeEventListener("focusin", uncover);
      wall?.destroy();
      canvas?.remove();
      stage.removeAttribute("data-lit");
      finishShut();
    },
  };
}
