import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type RefObject,
} from "react";
import type { CutHandle } from "./components/CutStage";
import { createDemo, markSeen, wasSeen, type Demo } from "./demo";

/** Everything a person can do. Any of it ends the example. */
const INTERRUPTIONS = [
  "pointerdown",
  "touchstart",
  "keydown",
  "focusin",
  "paste",
  "input",
  "wheel",
  "scroll",
] as const;

export const DEMO_BUTTON = "data-demo";

/**
 * @param atHome whether the home page is on screen
 * @param atTop false when the address goes straight to the examples
 */
export function useDemo(
  cut: RefObject<CutHandle | null>,
  atHome: boolean,
  atTop: boolean,
) {
  const [showing, setShowing] = useState(false);
  const demo = useRef<Demo | null>(null);
  const endedByButton = useRef(false);

  useEffect(() => {
    if (!atHome) {
      markSeen(); // a report already shows a result
      return;
    }
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const created = createDemo(
      {
        widen: () => cut.current?.widen(),
        open: () => cut.current?.open(),
      },
      setShowing,
      markSeen,
    );
    demo.current = created;
    if (still) created.show(true);
    else if (atTop && !wasSeen()) created.schedule();
    if (document.hidden) created.pause();

    const interrupt = (event: Event) => {
      const ended = created.interrupt();
      if (ended) {
        endedByButton.current =
          event.target instanceof Element &&
          event.target.closest(`[${DEMO_BUTTON}]`) !== null;
      } else if (event.type === "pointerdown" || event.type === "keydown") {
        endedByButton.current = false;
      }
    };
    const onVisibility = () =>
      document.hidden ? created.pause() : created.resume();
    for (const name of INTERRUPTIONS) {
      document.addEventListener(name, interrupt, {
        capture: true,
        passive: true,
      });
    }
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      for (const name of INTERRUPTIONS) {
        document.removeEventListener(name, interrupt, { capture: true });
      }
      document.removeEventListener("visibilitychange", onVisibility);
      created.destroy();
      demo.current = null;
      setShowing(false);
    };
  }, [cut, atHome, atTop]);

  const toggle = useCallback(() => {
    // The press that ended it is not a new request to see it.
    if (endedByButton.current) {
      endedByButton.current = false;
      return;
    }
    if (showing) demo.current?.hide();
    else {
      demo.current?.show(
        window.matchMedia("(prefers-reduced-motion: reduce)").matches,
      );
    }
  }, [showing]);

  return { showing, toggle };
}
