/**
 * The home page shows a made-up result once per visit, by opening the cut on
 * its own. These are the rules: when it starts, how long it stays, and that
 * anything a person does ends it.
 */
const SEEN_KEY = "skillgap-example-seen";

/** From the first screen being ready to the cut starting to open. */
export const START_MS = 1200;
/** From there to closing again. About one second of it is the opening. */
export const STAY_MS = 9000;

export interface DemoCut {
  widen(): void;
  open(): void;
}

export interface Demo {
  /** Shows it by itself, a moment from now. */
  schedule(): void;
  /** Shows it now. It stays until `hide` if nothing on the page may move. */
  show(still?: boolean): void;
  hide(): void;
  /** Someone did something. Returns whether that ended the example. */
  interrupt(): boolean;
  /** The tab is hidden or back. The time that is left does not run. */
  pause(): void;
  resume(): void;
  destroy(): void;
}

export function createDemo(
  cut: DemoCut,
  onChange: (showing: boolean) => void,
  onStart: () => void = () => {},
): Demo {
  let state: "idle" | "scheduled" | "showing" | "still" = "idle";
  let timer: ReturnType<typeof setTimeout> | undefined;
  let left = 0;
  let since = 0;
  let paused = false;

  function next() {
    if (state === "scheduled") show();
    else if (state === "showing") hide();
  }

  function run() {
    if (paused) return;
    since = Date.now();
    timer = setTimeout(next, left);
  }

  function wait(milliseconds: number) {
    clearTimeout(timer);
    left = milliseconds;
    run();
  }

  function show(still = false) {
    state = still ? "still" : "showing";
    onStart();
    onChange(true);
    cut.widen();
    if (still) clearTimeout(timer);
    else wait(STAY_MS);
  }

  function hide() {
    clearTimeout(timer);
    const wasShowing = state === "showing" || state === "still";
    state = "idle";
    if (!wasShowing) return;
    onChange(false);
    cut.open();
  }

  return {
    schedule() {
      state = "scheduled";
      wait(START_MS);
    },
    show,
    hide,
    interrupt() {
      if (state === "scheduled") {
        // Already busy with something: don't start later, over their work.
        clearTimeout(timer);
        state = "idle";
        onStart();
        return false;
      }
      if (state !== "showing") return false;
      hide();
      return true;
    },
    pause() {
      if (paused) return;
      paused = true;
      clearTimeout(timer);
      left = Math.max(0, left - (Date.now() - since));
    },
    resume() {
      if (!paused) return;
      paused = false;
      if (state === "scheduled" || state === "showing") run();
    },
    destroy() {
      clearTimeout(timer);
      state = "idle";
    },
  };
}

// Kept for the tab, so a visit that goes to a report and back plays it once.
let seenHere = false;

export function wasSeen(): boolean {
  try {
    return seenHere || sessionStorage.getItem(SEEN_KEY) !== null;
  } catch {
    return seenHere; // storage can be blocked
  }
}

export function markSeen() {
  seenHere = true;
  try {
    sessionStorage.setItem(SEEN_KEY, "1");
  } catch {
    // Then it is only remembered until the page is loaded again.
  }
}
