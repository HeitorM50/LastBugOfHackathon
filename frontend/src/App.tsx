import { useEffect, useRef } from "react";
import { ExamplesScreen } from "./components/ExamplesScreen";
import { InputScreen } from "./components/InputScreen";
import { ReportScreen } from "./components/ReportScreen";
import { Pieces } from "./components/Pieces";
import { examplesHref, inputHref, parseRoute, useHash } from "./route";

export function App() {
  const hash = useHash();
  const route = parseRoute(hash);
  const main = useRef<HTMLElement>(null);
  const shownHash = useRef(hash);

  // On navigation (not on first load), start the new screen from its top.
  useEffect(() => {
    if (shownHash.current === hash) return;
    shownHash.current = hash;
    window.scrollTo(0, 0);
    main.current?.focus({ preventScroll: true });
  }, [hash]);

  return (
    <>
      <header className="site-header wrap">
        <a className="brand" href={inputHref}>
          <Pieces verdict="contradicts" />
          SkillGap
        </a>
        <nav aria-label="Main">
          <a
            href={examplesHref}
            aria-current={route.screen === "examples" ? "page" : undefined}
          >
            Examples
          </a>
        </nav>
      </header>
      <main ref={main} tabIndex={-1}>
        {route.screen === "input" && <InputScreen />}
        {route.screen === "examples" && <ExamplesScreen />}
        {route.screen === "report" && (
          <ReportScreen key={route.link} link={route.link} />
        )}
      </main>
      <footer className="site-footer wrap">
        SkillGap reads a skill's files. It never runs them, and it can miss
        things.
      </footer>
    </>
  );
}
