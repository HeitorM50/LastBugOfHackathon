interface Handlers {
  y(): number;
  /** Stops whatever is moving. Returns where the roll is. */
  grab(): number;
  /** side goes from -1 (left edge) to 1 (right edge). */
  move(y: number, speed: number, side: number): void;
  release(speed: number): void;
  toggle(): void;
  /** Uncovers more, or less when negative, in percent. */
  step(by: number): void;
}

const TAP = 4; // pixels a finger may move and still count as a tap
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
 * Mouse, touch, pen and keyboard. Touch only starts on the roll, so the page
 * still scrolls from anywhere else. A mouse can also pull the label itself.
 */
export function listenForDrag(
  pack: HTMLElement,
  grip: HTMLElement,
  handlers: Handlers,
): () => void {
  let drag: {
    id: number;
    startY: number;
    rollY: number;
    onGrip: boolean;
    moved: boolean;
    recent: { y: number; time: number }[];
  } | null = null;

  // The page can scroll during a drag, so measure from the pack, not the screen.
  const inPack = (event: PointerEvent) =>
    event.clientY - pack.getBoundingClientRect().top;

  function speed(now: number) {
    const recent = drag?.recent.filter((p) => now - p.time < RECENT_MS) ?? [];
    const first = recent[0];
    const last = recent.at(-1);
    if (!first || !last || last.time - first.time < 8) return 0;
    return ((last.y - first.y) / (last.time - first.time)) * 1000;
  }

  function down(event: PointerEvent) {
    if (drag || event.button !== 0 || grip.hidden) return;
    const y = inPack(event);
    const onGrip = grip.contains(event.target as Node);
    if (!onGrip && (event.pointerType !== "mouse" || y > handlers.y())) return;
    pack.setPointerCapture(event.pointerId);
    pack.toggleAttribute("data-held", true);
    drag = {
      id: event.pointerId,
      startY: y,
      rollY: handlers.grab(),
      onGrip,
      moved: false,
      recent: [{ y, time: event.timeStamp }],
    };
  }

  function move(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.id) return;
    if (event.buttons === 0) {
      up(event); // let go where the browser didn't tell us
      return;
    }
    const y = inPack(event);
    drag.recent.push({ y, time: event.timeStamp });
    if (drag.recent.length > 12) drag.recent.shift();
    if (!drag.moved && Math.abs(y - drag.startY) < TAP) return;
    drag.moved = true;
    const box = pack.getBoundingClientRect();
    const side = ((event.clientX - box.left) / box.width) * 2 - 1;
    handlers.move(
      drag.rollY + y - drag.startY,
      speed(event.timeStamp),
      Math.max(-1, Math.min(1, side)),
    );
  }

  // Also called when the browser takes the pointer away, so it never sticks.
  function up(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.id) return;
    const ended = drag;
    const lastSpeed = speed(event.timeStamp);
    drag = null;
    pack.toggleAttribute("data-held", false);
    handlers.release(ended.moved && event.type === "pointerup" ? lastSpeed : 0);
    // Not everyone can drag: a tap on the roll covers or uncovers the code.
    if (!ended.moved && ended.onGrip && event.type === "pointerup") {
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

  pack.addEventListener("pointerdown", down);
  pack.addEventListener("pointermove", move);
  pack.addEventListener("pointerup", up);
  pack.addEventListener("pointercancel", up);
  pack.addEventListener("lostpointercapture", up);
  grip.addEventListener("keydown", key);
  return () => {
    pack.removeEventListener("pointerdown", down);
    pack.removeEventListener("pointermove", move);
    pack.removeEventListener("pointerup", up);
    pack.removeEventListener("pointercancel", up);
    pack.removeEventListener("lostpointercapture", up);
    grip.removeEventListener("keydown", key);
  };
}
