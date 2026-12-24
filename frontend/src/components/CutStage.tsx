import {
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  type ReactNode,
  type Ref,
} from "react";
import { createCut, type Cut } from "../cut/cut";
import type { Shape, Tone } from "../cut/shapes";
import { HalfWord } from "./Word";

export interface CutHandle {
  shut(quick?: boolean): Promise<void>;
  open(): void;
  widen(): void;
}

interface Props {
  ref: Ref<CutHandle>;
  tone: Tone;
  shape: Shape;
  /** Something is still being read. */
  busy: boolean;
  /** Changes every time there is something new in the cut. */
  contentKey: string;
  label: string;
  /** What the cut holds. */
  children: ReactNode;
  /** Seen only when the cut is pulled wide open. It repeats what is written
   * elsewhere, so screen readers skip it. */
  above?: ReactNode;
  below?: ReactNode;
}

const HINT_DELAY_MS = 2400;
const SHORT_WAIT_MS = 160;

/** The giant word, its two halves, and what is between them. */
export function CutStage({
  ref,
  tone,
  shape,
  busy,
  contentKey,
  label,
  children,
  above,
  below,
}: Props) {
  const stage = useRef<HTMLDivElement>(null);
  const cut = useRef<Cut | null>(null);

  useLayoutEffect(() => {
    if (!stage.current) return;
    const created = createCut(stage.current);
    cut.current = created;
    return () => {
      created.destroy();
      cut.current = null;
    };
  }, []);

  useImperativeHandle(
    ref,
    () => ({
      shut: (quick) => cut.current?.shut(quick) ?? Promise.resolve(),
      open: () => cut.current?.open(),
      widen: () => cut.current?.widen(),
    }),
    [],
  );

  useLayoutEffect(() => {
    cut.current?.refresh({ tone, shape, busy });
    if (!busy) {
      cut.current?.open();
      return;
    }
    // A quick answer goes straight to its report, without a flash of this.
    const timer = setTimeout(() => cut.current?.open(), SHORT_WAIT_MS);
    return () => clearTimeout(timer);
  }, [tone, shape, busy, contentKey]);

  // Once, after everything settles. The home page has its example instead.
  const hint = !busy && tone !== "home";
  useLayoutEffect(() => {
    if (!hint) return;
    const timer = setTimeout(() => cut.current?.nudge(), HINT_DELAY_MS);
    return () => clearTimeout(timer);
  }, [hint]);

  return (
    <div className="stage" ref={stage}>
      <div className="paper">
        <div className="on-paper">
          <section
            className="content"
            aria-label={label}
            // The form speaks for itself, only when there is an error.
            aria-live={tone === "home" && !busy ? undefined : "polite"}
          >
            {children}
          </section>
          {above && (
            <div className="more more-up" aria-hidden="true">
              {above}
            </div>
          )}
          {below && (
            <div className="more more-down" aria-hidden="true">
              {below}
            </div>
          )}
        </div>
      </div>
      <div className="inside inside-up" />
      <div className="inside inside-down" />
      <div className="half half-up" data-half="up">
        <HalfWord shape={shape} side="up" />
      </div>
      <div className="half half-down" data-half="down">
        <HalfWord shape={shape} side="down" />
      </div>
      <div className="handle handle-up" data-half="up" aria-hidden="true">
        <span>
          <svg viewBox="0 0 24 12" width="24" height="12">
            <path d="M3 10l9-7 9 7" />
          </svg>
        </span>
      </div>
      <div
        className="handle handle-down"
        data-half="down"
        role="slider"
        tabIndex={0}
        aria-label="Open or shut the white band"
        title="Drag to open the white band. Click to shut it."
        aria-orientation="vertical"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={0}
      >
        <span>
          <svg viewBox="0 0 24 12" width="24" height="12" aria-hidden="true">
            <path d="M3 2l9 7 9-7" />
          </svg>
          <em aria-hidden="true">Drag</em>
        </span>
      </div>
    </div>
  );
}
