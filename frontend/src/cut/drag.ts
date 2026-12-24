export type Half = "up" | "down";

interface Handlers {
  /** Stops whatever is moving. Returns the opening, or null to refuse. */
  grab(half: Half): number | null;
  move(opening: number): void;
  release(speed: number): void;
  toggle(): void;
  /** Opens more, or less when negative, in percent. */
  step(by: number): void;
}

const TAP = 5; // pixels a finger may move and still count as a tap
const RECENT_MS = 90; // the last moves, which give the speed when let go
const KEYS: Record<string, number> = {
  ArrowUp: 10,
  ArrowRight: 10,
  ArrowDown: -10,
  ArrowLeft: -10,
  PageUp: 25,
  PageDown: -25,
  End: 100,
  Home: -100,
};

/**
 * Mouse, touch, pen and keyboard. Touch only starts on the two handles, so the
 * page still scrolls from anywhere else. A mouse or a pen can pull the word
 * itself. Pulling a half away from the cut opens it.
 */
export function listenForDrag(
  stage: HTMLElement,
  slider: HTMLElement,
  handlers: Handlers,
): () => void {
  let drag: {
    id: number;
    sign: number;
    startY: number;
    from: number;
    onHandle: boolean;
    moved: boolean;
    recent: { at: number; time: number }[];
  } | null = null;

  // The page can scroll during a drag, so measure from the stage.
  const inStage = (event: PointerEvent) =>
    event.clientY - stage.getBoundingClientRect().top;

  function speed(now: number) {
    const recent = drag?.recent.filter((p) => now - p.time < RECENT_MS) ?? [];
    const first = recent[0];
    const last = recent.at(-1);
    if (!first || !last || last.time - first.time < 8) return 0;
    return ((last.at - first.at) / (last.time - first.time)) * 1000;
  }

  function down(event: PointerEvent) {
    if (drag || event.button !== 0) return;
    const target = event.target as Element;
    const half = target.closest<HTMLElement>("[data-half]")?.dataset.half;
    if (half !== "up" && half !== "down") return;
    const onHandle = target.closest(".handle") !== null;
    if (!onHandle && event.pointerType === "touch") return;
    const from = handlers.grab(half);
    if (from === null) return;
    // Keep the browser from selecting text or starting its own drag.
    event.preventDefault();
    if (onHandle)
      slider.focus({
        preventScroll: true,
        focusVisible: false,
      } as FocusOptions);
    stage.setPointerCapture(event.pointerId);
    stage.toggleAttribute("data-held", true);
    drag = {
      id: event.pointerId,
      sign: half === "up" ? -1 : 1,
      startY: inStage(event),
      from,
      onHandle,
      moved: false,
      recent: [{ at: from, time: event.timeStamp }],
    };
  }

  function move(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.id) return;
    if (event.buttons === 0) {
      up(event); // let go where the browser didn't tell us
      return;
    }
    const by = (inStage(event) - drag.startY) * drag.sign;
    drag.recent.push({ at: drag.from + by, time: event.timeStamp });
    if (drag.recent.length > 12) drag.recent.shift();
    if (!drag.moved && Math.abs(by) < TAP) return;
    drag.moved = true;
    handlers.move(drag.from + by);
  }

  // Also called when the browser takes the pointer away, so it never sticks.
  function up(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.id) return;
    const ended = drag;
    const lastSpeed = speed(event.timeStamp);
    drag = null;
    stage.toggleAttribute("data-held", false);
    handlers.release(ended.moved && event.type === "pointerup" ? lastSpeed : 0);
    // Not everyone can drag: a tap on a handle shuts or opens the cut.
    if (!ended.moved && ended.onHandle && event.type === "pointerup") {
      handlers.toggle();
    }
  }

  function key(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const by = KEYS[event.key];
    if (by !== undefined) handlers.step(by);
    else if (event.key === "Enter" || event.key === " ") handlers.toggle();
    else return;
    event.preventDefault();
  }

  stage.addEventListener("pointerdown", down);
  stage.addEventListener("pointermove", move);
  stage.addEventListener("pointerup", up);
  stage.addEventListener("pointercancel", up);
  stage.addEventListener("lostpointercapture", up);
  slider.addEventListener("keydown", key);
  return () => {
    stage.removeEventListener("pointerdown", down);
    stage.removeEventListener("pointermove", move);
    stage.removeEventListener("pointerup", up);
    stage.removeEventListener("pointercancel", up);
    stage.removeEventListener("lostpointercapture", up);
    slider.removeEventListener("keydown", key);
  };
}
