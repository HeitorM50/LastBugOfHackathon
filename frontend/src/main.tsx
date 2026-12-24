import "@fontsource-variable/onest";
import "@fontsource/bagel-fat-one/latin.css";
import "@fontsource/dm-mono/latin-500.css";
import "./styles.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
