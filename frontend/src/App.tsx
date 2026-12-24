import { useEffect, useRef } from "react";
import { EXAMPLES_ID, HomeScreen } from "./components/HomeScreen";
import { ReportScreen } from "./components/ReportScreen";
import { examplesHref, inputHref, parseRoute, useHash } from "./route";

function goToExamples() {
  const title = document.getElementById(EXAMPLES_ID);
  title?.scrollIntoView({ block: "center" });
  title?.focus({ preventScroll: true });
}

export function App() {
  const hash = useHash();
  const route = parseRoute(hash);
  const main = useRef<HTMLElement>(null);
  const shownHash = useRef<string | null>(null);

  // On navigation, start the new screen from its top, or from the examples.
  useEffect(() => {
    if (shownHash.current === hash) return;
    const firstLoad = shownHash.current === null;
    shownHash.current = hash;
    if (hash === examplesHref) goToExamples();
    else if (!firstLoad) {
      window.scrollTo(0, 0);
      main.current?.focus({ preventScroll: true });
    }
  }, [hash]);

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
      <main ref={main} tabIndex={-1}>
        {route.screen === "home" ? (
          <HomeScreen />
        ) : (
          <ReportScreen key={route.link} link={route.link} />
        )}
      </main>
    </>
  );
}
