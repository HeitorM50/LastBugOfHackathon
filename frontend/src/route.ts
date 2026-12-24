import { useSyncExternalStore } from "react";

export type Route =
  | { screen: "home"; examples: boolean }
  | { screen: "report"; link: string }
  | { screen: "example"; skill: string };

export const inputHref = "#/";
export const examplesHref = "#/examples";
export const reportHref = (link: string) =>
  `#/report/${encodeURIComponent(link)}`;
/** Made-up examples have their own addresses, apart from every real link. */
export const exampleHref = (skill: string) => `#/example/${skill}`;

/** The whole address of a screen, to send to someone. */
export const addressOf = (href: string) =>
  window.location.origin + window.location.pathname + href;

export function parseRoute(hash: string): Route {
  const report = /^#\/report\/(.+)$/.exec(hash);
  if (report?.[1]) {
    try {
      return { screen: "report", link: decodeURIComponent(report[1]) };
    } catch {
      // Broken address: show the home screen.
    }
  }
  const example = /^#\/example\/([\w-]+)$/.exec(hash);
  if (example?.[1]) return { screen: "example", skill: example[1] };
  return { screen: "home", examples: hash === examplesHref };
}

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash);
}
