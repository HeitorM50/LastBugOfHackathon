import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { wakeServer } from "./analyze";
import { CutStage, type CutHandle } from "./components/CutStage";
import { EXAMPLES_ID, HomeRest, homeView } from "./components/Home";
import {
  failedView,
  ReportRest,
  reportView,
  waitingView,
} from "./components/Report";
import { examplesHref, inputHref, useHash } from "./route";
import { sceneTitle, useScene, type Scene } from "./scene";
import { useDemo } from "./useDemo";

function goToExamples() {
  const title = document.getElementById(EXAMPLES_ID);
  title?.scrollIntoView({ block: "start" });
  title?.focus({ preventScroll: true });
}

/** Same screen, maybe with another line in the cut. */
const sameScreen = (a: Scene, b: Scene) =>
  a.kind === b.kind &&
  (a.kind === "home" || (b.kind !== "home" && a.link === b.link));

export function App() {
  const hash = useHash();
  const { scene, reading, retry, choose } = useScene(hash);
  const [shown, setShown] = useState<Scene>(scene);
  const cut = useRef<CutHandle>(null);
  const latest = useRef(scene);
  const shutting = useRef(false);
  const [startHash] = useState(hash);
  const [navigated, setNavigated] = useState(false);

  if (!navigated && hash !== startHash) setNavigated(true);

  // The cut shuts on the old scene, the scene changes, and it opens again.
  useEffect(() => {
    latest.current = scene;
    if (shown === scene || shutting.current) return;
    shutting.current = true;
    void cut.current?.shut(sameScreen(scene, shown)).then(() => {
      shutting.current = false;
      setShown(latest.current);
    });
  }, [scene, shown]);

  // Start a new screen from its top, and read its title out.
  const before = useRef<Scene>(shown);
  useLayoutEffect(() => {
    const from = before.current;
    before.current = shown;
    const { name, heading } = sceneTitle(shown);
    document.title =
      shown.kind === "home"
        ? `${name}: ${heading}`
        : `${name}: ${heading} | SkillGap`;
    if (sameScreen(from, shown)) return;
    const sameLink =
      from.kind !== "home" && shown.kind !== "home" && from.link === shown.link;
    if (!sameLink) window.scrollTo(0, 0);
    if (shown.kind === "home" && window.location.hash === examplesHref) return;
    const focus = document.activeElement;
    // Opening the page is not a navigation, and someone may have moved on.
    if (!navigated) return;
    if (sameLink && focus && focus !== document.body) return;
    document.querySelector("h1")?.focus({ preventScroll: true });
  }, [shown, navigated]);

  const atHome = shown.kind === "home";
  useEffect(() => {
    if (atHome && hash === examplesHref) goToExamples();
  }, [atHome, hash]);

  // A free server sleeps. Start it while the visitor looks for a link.
  useEffect(() => {
    if (atHome) wakeServer();
  }, [atHome]);

  const demo = useDemo(cut, atHome, hash !== examplesHref);

  const view =
    shown.kind === "home"
      ? homeView(demo)
      : shown.kind === "waiting"
        ? waitingView(shown, reading)
        : shown.kind === "failed"
          ? failedView(shown, () => {
              setNavigated(true);
              retry();
            })
          : reportView(shown);

  return (
    <>
      <header>
        <a className="brand" href={inputHref}>
          SkillGap
        </a>
        <a
          href={examplesHref}
          onClick={() => {
            // Same address, so the browser won't announce a navigation.
            if (hash === examplesHref) goToExamples();
          }}
        >
          Examples
        </a>
      </header>
      <main className={`scene scene-${shown.kind}`}>
        <div className="lead">{view.lead}</div>
        <CutStage
          ref={cut}
          tone={view.tone}
          shape={view.shape}
          busy={shown.kind === "waiting"}
          contentKey={view.contentKey}
          label={view.label}
          above={view.above}
          below={view.below}
        >
          {view.content}
        </CutStage>
        {shown.kind === "home" ? (
          <HomeRest />
        ) : shown.kind === "done" ? (
          <ReportRest
            scene={shown}
            // Marks the choice at once, before the cut opens on it.
            pick={
              scene.kind === "done" && scene.link === shown.link
                ? scene.pick
                : shown.pick
            }
            onPick={choose}
          />
        ) : (
          view.rest
        )}
      </main>
    </>
  );
}
