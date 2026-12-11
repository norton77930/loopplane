import { initTheme } from "@loopplane/cowork-presentation";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { DesktopI18nProvider } from "./i18n";
import { createTransportFromWindow } from "./sidecar";
import "./styles.css";

// Apply the stored theme, else the OS theme, before first paint.
initTheme();

const root = document.getElementById("root");
const transport = createTransportFromWindow();
if (root) {
  createRoot(root).render(
    <StrictMode>
      <DesktopI18nProvider>
        <App
          transport={transport}
          initialPhase={transport ? "starting" : "unavailable"}
        />
      </DesktopI18nProvider>
    </StrictMode>,
  );
}
