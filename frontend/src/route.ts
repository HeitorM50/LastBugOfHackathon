import { useSyncExternalStore } from "react";

export type Route =
  | { screen: "input" }
  | { screen: "examples" }
  | { screen: "report"; link: string };

export const inputHref = "#/";
export const examplesHref = "#/examples";
export const reportHref = (link: string) =>
  `#/report/${encodeURIComponent(link)}`;

export function parseRoute(hash: string): Route {
  if (hash === examplesHref) return { screen: "examples" };
  const report = /^#\/report\/(.+)$/.exec(hash);
  if (report?.[1]) {
    try {
      return { screen: "report", link: decodeURIComponent(report[1]) };
    } catch {
      return { screen: "input" };
    }
  }
  return { screen: "input" };
}

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash);
}
