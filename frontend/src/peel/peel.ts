import { listenForDrag } from "./drag";
import {
  ease,
  limits,
  openAt,
  resist,
  rollOf,
  rollY,
  slide,
  type PackSize,
  type PeelState,
  type Slide,
} from "./geometry";

type Engine = typeof import("./webgl");
type Renderer = ReturnType<Engine["createRenderer"]>;

export type LabelState = "closed" | "waiting" | "open";

// Room around the label for the roll and its shadow, in pixels.
const SPACE = 90;
const SPACE_BELOW = 44;
const PEEL_MS = 1500;
const TOGGLE_MS = 700;
const KEY_MS = 220;
const MAX_SPEED = 2600;
const MAX_TILT = 0.022;
const LOAD_WAIT_MS = 1500;
// Average frame time above which the drawn label gives way to the CSS one.
const SLOW_FRAME_MS = 34;

/**
 * Rolls up the label of a pack. The pack is complete HTML and CSS without this:
 * the CSS label is what people see before the drawing loads, with reduced
 * motion, without WebGL, after an error, and on slow devices.
 */
export function createPeel(
  pack: HTMLElement,
  host: HTMLElement,
  grip: HTMLElement,
  initial: LabelState,
) {
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const state: PeelState = {
    open: initial === "open" ? 1 : 0,
    waiting: initial === "waiting" ? 1 : 0,
    phase: 0,
    nudge: 0,
    tilt: 0,
  };
  let nudgeTo = 0;
  let engine: Engine | null = null;
  let renderer: Renderer | null = null;
  let canvas: HTMLCanvasElement | null = null;
  let sideSpace = 0;
  let animation: {
    from: number;
    to: number;
    ms: number;
    start: number | null;
  } | null = null;
  let held: { y: number; tilt: number } | null = null; // by a pointer
  let sliding: Slide | null = null; // by itself, after a pull
  let frame = 0;
  let last = 0;
  let average = 0;
  let slowFrames = 0;
  let visible = true;
  let destroyed = false;
  let request = 0;

  function measure(): PackSize {
    const gap = pack.querySelector<HTMLElement>(".gap");
    return {
      width: pack.offsetWidth,
      height: pack.offsetHeight,
      gapTop: gap?.offsetTop ?? 0,
      gapHeight: gap?.offsetHeight ?? 0,
    };
  }

  /** How much of what is under the label shows, from 0 to 100. */
  function uncovered(size = measure()) {
    const range = limits(size);
    const y = rollY({ ...state, nudge: 0, tilt: 0 }, size);
    const part = (range.covered - y) / (range.covered - range.uncovered);
    return Math.round(Math.min(1, Math.max(0, part)) * 100);
  }

  function paint() {
    const size = measure();
    const { width, height } = size;
    // The CSS label can't bend one corner, so it stays closed while waiting.
    const shown = renderer ? state : { ...state, waiting: 0 };
    const roll = rollOf(shown, size);
    const y = rollY(shown, size);
    grip.style.transform = `translateY(${y}px) rotate(${-roll.angle}rad)`;
    const value = uncovered(size);
    if (grip.ariaValueNow !== String(value)) {
      grip.ariaValueNow = String(value);
      grip.ariaValueText =
        value === 0
          ? "Code covered"
          : value === 100
            ? "Code uncovered"
            : `${value}% uncovered`;
    }
    pack.toggleAttribute("data-covered", value < 50);
    if (renderer) {
      renderer.render({
        ...roll,
        size: [width, height],
        view: [width + sideSpace * 2, height + SPACE + SPACE_BELOW],
        offset: [sideSpace, SPACE],
      });
      return;
    }
    const left = roll.fold / roll.dir[1];
    const right = (roll.fold - width * roll.dir[0]) / roll.dir[1];
    pack.style.setProperty("--fold-left", `${left}px`);
    pack.style.setProperty("--fold-right", `${right}px`);
    pack.style.setProperty(
      "--roll",
      `${roll.radius * Math.min(1, state.open * 20)}px`,
    );
    pack.style.setProperty("--tilt", `${-roll.angle}rad`);
  }

  function showCssLabel() {
    renderer?.dispose();
    renderer = null;
    canvas?.remove();
    canvas = null;
    delete pack.dataset.drawn;
    paint();
  }

  /** Prints the label again, after its text or its size changed. */
  function refresh() {
    if (destroyed) return;
    if (renderer && engine && canvas) {
      const width = pack.offsetWidth;
      const height = pack.offsetHeight;
      const box = pack.getBoundingClientRect();
      const room = document.documentElement.clientWidth - box.right;
      sideSpace = Math.max(0, Math.floor(Math.min(SPACE, box.left, room)));
      const fullWidth = width + sideSpace * 2;
      const fullHeight = height + SPACE + SPACE_BELOW;
      const limit = renderer.maxSize / Math.max(fullWidth, fullHeight);
      if (limit < 1) {
        showCssLabel(); // too long to draw sharply
        return;
      }
      const scale = Math.min(window.devicePixelRatio, 2, limit);
      canvas.style.left = `${-sideSpace}px`;
      canvas.style.top = `${-SPACE}px`;
      canvas.style.width = `${fullWidth}px`;
      canvas.style.height = `${fullHeight}px`;
      renderer.resize(fullWidth, fullHeight, scale);
      renderer.setLabel(
        engine.printLabel(pack, Math.min(Math.max(scale, 1.5), limit)),
      );
    }
    paint();
  }

  function tick(now: number) {
    frame = 0;
    if (destroyed || !visible || document.hidden) {
      last = 0;
      return;
    }
    // A single long pause is not a slow device.
    const passed = last ? Math.min(100, now - last) : 0;
    if (renderer && passed) {
      average = average ? average * 0.85 + passed * 0.15 : passed;
      if (average > SLOW_FRAME_MS && passed > SLOW_FRAME_MS) slowFrames++;
      else slowFrames = 0;
      if (slowFrames > 5) showCssLabel();
    }

    let moving = false;
    if (animation) {
      animation.start ??= now;
      const progress = Math.min(1, (now - animation.start) / animation.ms);
      state.open =
        animation.from + (animation.to - animation.from) * ease(progress);
      if (progress < 1) moving = true;
      else {
        state.waiting = 0;
        animation = null;
      }
    } else if (held || sliding) {
      const size = measure();
      // The corner that was lifting comes along with the rest of the label.
      state.waiting = state.waiting > 0.02 ? state.waiting * 0.8 : 0;
      if (sliding) {
        const { uncovered: min, covered: max } = limits(size);
        const next = slide(
          sliding,
          Math.min(32, passed || 16) / 1000,
          min,
          max,
        );
        sliding = next.done ? null : next;
        state.open = openAt(next.y, state, size);
      } else if (held) {
        state.open = openAt(held.y, state, size);
      }
      moving = sliding !== null || state.waiting > 0;
    } else if (state.waiting && renderer) {
      state.phase += (Math.min(50, passed) / 1000) * 2.2;
      moving = true;
    }
    const lean = (held?.tilt ?? 0) - state.tilt;
    if (Math.abs(lean) > 0.0004) {
      state.tilt += lean * 0.16;
      moving = true;
    } else if (!held) state.tilt = 0;
    const left = nudgeTo - state.nudge;
    if (Math.abs(left) > 0.3) {
      state.nudge += left * 0.14;
      moving = true;
    }
    last = moving ? now : 0;
    paint();
    if (moving) frame = requestAnimationFrame(tick);
  }

  function run() {
    if (!frame && !destroyed) frame = requestAnimationFrame(tick);
  }

  function moveTo(to: number, ms: number) {
    sliding = null;
    nudgeTo = 0;
    if (motion.matches) {
      animation = null;
      state.open = to;
      state.waiting = 0;
      paint();
      return;
    }
    animation = { from: state.open, to, ms, start: null };
    run();
  }

  /** Moves the roll until the given part, from 0 to 100, is uncovered. */
  function uncover(value: number, ms: number) {
    const size = measure();
    const range = limits(size);
    const part = Math.min(100, Math.max(0, value)) / 100;
    const y = range.covered + (range.uncovered - range.covered) * part;
    const rest = { ...state, nudge: 0, tilt: 0, waiting: 0 };
    moveTo(openAt(y, rest, size), ms);
  }

  const target = () => {
    const size = measure();
    return animation ? uncoveredAt(animation.to, size) : uncovered(size);
  };
  function uncoveredAt(open: number, size: PackSize) {
    const range = limits(size);
    const y = rollY({ open, waiting: 0, phase: 0, nudge: 0, tilt: 0 }, size);
    return ((range.covered - y) / (range.covered - range.uncovered)) * 100;
  }

  const stopListening = listenForDrag(pack, grip, {
    y: () => rollY(state, measure()),
    grab() {
      request++; // a peel that was about to start doesn't
      animation = null;
      sliding = null;
      state.nudge = nudgeTo = 0;
      held = { y: rollY(state, measure()), tilt: 0 };
      return held.y;
    },
    move(y, speed, side) {
      const range = limits(measure());
      const pull = Math.max(-1, Math.min(1, speed / 900));
      held = {
        y: resist(y, range.uncovered, range.covered),
        tilt: motion.matches ? 0 : -pull * side * MAX_TILT,
      };
      run();
    },
    release(speed) {
      if (!held) return;
      const range = limits(measure());
      const y = held.y;
      held = null;
      if (motion.matches) {
        const rest = Math.min(range.covered, Math.max(range.uncovered, y));
        state.waiting = state.tilt = 0;
        state.open = openAt(rest, state, measure());
        paint();
        return;
      }
      sliding = {
        y,
        speed: Math.max(-MAX_SPEED, Math.min(MAX_SPEED, speed)),
      };
      run();
    },
    toggle: () => uncover(target() > 50 ? 0 : 100, TOGGLE_MS),
    step: (by) => uncover(target() + by, KEY_MS),
  });

  function reveal() {
    if (!held && target() < 99) uncover(100, TOGGLE_MS);
  }
  // Nobody should tab into code they can't see.
  const onFocus = (event: FocusEvent) => {
    if (!grip.contains(event.target as Node)) reveal();
  };
  pack.addEventListener("focusin", onFocus);

  async function load() {
    if (motion.matches) return;
    try {
      const [module] = await Promise.all([
        import("./webgl"),
        document.fonts.ready,
      ]);
      if (destroyed || motion.matches) return;
      const drawing = document.createElement("canvas");
      renderer = module.createRenderer(drawing);
      engine = module;
      canvas = drawing;
      drawing.addEventListener("webglcontextlost", (event) => {
        event.preventDefault();
        if (!destroyed && canvas === drawing) showCssLabel();
      });
      host.append(drawing);
      refresh();
      if (renderer) pack.dataset.drawn = "";
      run();
    } catch {
      showCssLabel();
    }
  }

  const resizing = new ResizeObserver(refresh);
  resizing.observe(pack);
  const watching = new IntersectionObserver(([entry]) => {
    visible = entry?.isIntersecting ?? true;
    if (visible) run();
  });
  watching.observe(pack);
  const onMotionChange = () => {
    if (!motion.matches) return;
    if (animation) state.open = animation.to;
    animation = null;
    if (sliding) uncover(uncovered(), 0);
    sliding = null;
    state.tilt = 0;
    state.waiting = 0;
    state.nudge = nudgeTo = 0;
    showCssLabel();
  };
  document.addEventListener("visibilitychange", run);
  document.fonts.addEventListener("loadingdone", refresh);
  motion.addEventListener("change", onMotionChange);

  paint();
  const loaded = load();

  return {
    refresh,
    async show(next: LabelState) {
      const current = ++request;
      if (next !== "open") {
        animation = sliding = held = null;
        state.tilt = 0;
        state.open = 0;
        state.waiting = next === "waiting" ? 1 : 0;
        refresh();
        run();
        return;
      }
      if (state.open === 1) return;
      // Give the drawing a moment to arrive, so the label peels only once.
      await Promise.race([
        loaded,
        new Promise((resolve) => setTimeout(resolve, LOAD_WAIT_MS)),
      ]);
      if (destroyed || current !== request) return;
      moveTo(1, PEEL_MS);
    },
    /** Shows what is under the label, if someone covered it. */
    reveal,
    /** Rolls a few more pixels, to show that the roll moves. */
    nudge(pixels: number) {
      if (motion.matches || held || sliding) return;
      nudgeTo = pixels;
      run();
    },
    destroy() {
      destroyed = true;
      stopListening();
      pack.removeEventListener("focusin", onFocus);
      cancelAnimationFrame(frame);
      resizing.disconnect();
      watching.disconnect();
      document.removeEventListener("visibilitychange", run);
      document.fonts.removeEventListener("loadingdone", refresh);
      motion.removeEventListener("change", onMotionChange);
      renderer?.dispose();
      canvas?.remove();
      delete pack.dataset.drawn;
    },
  };
}

export type Peel = ReturnType<typeof createPeel>;
