import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

const LOCAL_API = "http://127.0.0.1:8410"; // the port in the README

/** VITE_API_URL, checked now: a mistake would only show up in the browser. */
function readApiUrl(value: string | undefined, onVercel: boolean): URL {
  if (onVercel && !value?.startsWith("https://")) {
    throw new Error(
      "Set VITE_API_URL to the https:// address of the API in the Vercel project, and deploy again.",
    );
  }
  const url = new URL(value || LOCAL_API);
  if (!/^https?:$/.test(url.protocol)) {
    throw new Error("VITE_API_URL must start with https:// or http://.");
  }
  return url;
}

/**
 * The page shows text from hostile repositories. It is only ever text, and
 * with this a mistake there could not run or load anything either. It is in the
 * page, not in vercel.json, because it needs the address of the API.
 */
function contentSecurityPolicy(api: URL): Plugin {
  const policy = [
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "font-src 'self'",
    "img-src 'self'",
    `connect-src ${api.origin}`,
    "base-uri 'none'",
    "form-action 'none'",
  ].join("; ");
  return {
    name: "content-security-policy",
    apply: "build", // the development server needs inline code
    transformIndexHtml: () => [
      {
        tag: "meta",
        attrs: { "http-equiv": "Content-Security-Policy", content: policy },
        injectTo: "head-prepend",
      },
    ],
  };
}

export default defineConfig(({ mode }) => {
  const { VITE_API_URL, VERCEL } = loadEnv(mode, ".", ["VITE_", "VERCEL"]);
  const api = readApiUrl(VITE_API_URL, Boolean(VERCEL));
  return {
    plugins: [react(), contentSecurityPolicy(api)],
    define: { __API_URL__: JSON.stringify(api.href.replace(/\/+$/, "")) },
    build: { assetsInlineLimit: 0 }, // the policy allows no data: addresses
  };
});
