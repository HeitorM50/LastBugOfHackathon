import { ease, rollOf, type PeelState } from "./geometry";

type Engine = typeof import("./webgl");
type Renderer = ReturnType<Engine["createRenderer"]>;

export type LabelState = "closed" | "waiting" | "open";

// Room around the label for the roll and its shadow, in pixels.
const SPACE = 90;
const SPACE_BELOW = 44;
const PEEL_MS = 1500;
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
  initial: LabelState,
) {
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const state: PeelState = {
    open: initial === "open" ? 1 : 0,
    waiting: initial === "waiting" ? 1 : 0,
    phase: 0,
    nudge: 0,
  };
  let nudgeTo = 0;
  let engine: Engine | null = null;
  let renderer: Renderer | null = null;
  let canvas: HTMLCanvasElement | null = null;
  let sideSpace = 0;
  let animation: { from: number; to: number; start: number | null } | null =
    null;
  let frame = 0;
  let last = 0;
  let average = 0;
  let slowFrames = 0;
  let visible = true;
  let destroyed = false;
  let request = 0;

  function paint() {
    const gap = pack.querySelector<HTMLElement>(".gap");
    if (!gap) return;
    const width = pack.offsetWidth;
    const height = pack.offsetHeight;
    // The CSS label can't bend one corner, so it stays closed while waiting.
    const shown = renderer ? state : { ...state, waiting: 0 };
    const roll = rollOf(shown, {
      width,
      height,
      gapTop: gap.offsetTop,
      gapHeight: gap.offsetHeight,
    });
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
      `${roll.radius * Math.min(1, state.open * 4)}px`,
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
      const progress = Math.min(1, (now - animation.start) / PEEL_MS);
      state.open =
        animation.from + (animation.to - animation.from) * ease(progress);
      if (progress < 1) moving = true;
      else {
        state.waiting = 0;
        animation = null;
      }
    } else if (state.waiting && renderer) {
      state.phase += (Math.min(50, passed) / 1000) * 2.2;
      moving = true;
    }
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
        animation = null;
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
      if (motion.matches) {
        state.open = 1;
        state.waiting = 0;
        paint();
        return;
      }
      animation = { from: state.open, to: 1, start: null };
      run();
    },
    /** Rolls a few more pixels, as an answer to the pointer or a click. */
    nudge(pixels: number) {
      if (motion.matches) return;
      nudgeTo = pixels;
      run();
    },
    destroy() {
      destroyed = true;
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
