// Capture entry for the web app (issue #72): the real AppRoot, signed in, over a
// scripted fetch fed from fixture data. Served only by `npm run capture`.

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { driveCapture, readCaptureRequest } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/driver";
import { seedConversationNotes } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/player";
import { ApiClient } from "../api/client";
import { AppRoot } from "../AppRoot";
import { ToastProvider } from "../components/Toast";
import { I18nProvider } from "../i18n/i18n";
import { initTheme } from "../theme/theme";
import "../styles.css";
import { fixtureFetch } from "./fixtureFetch";

const request = readCaptureRequest("web");
seedConversationNotes(request.fix.conversations, { folders: false });
const scripted = fixtureFetch(request.fix, request.state.run?.(request.fix));
if (request.state.signedOut) sessionStorage.removeItem("loopplane.token");
else sessionStorage.setItem("loopplane.token", "capture");
initTheme();

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <I18nProvider>
        <ToastProvider>
          <AppRoot makeClient={(token) => new ApiClient({ authHeader: `Bearer ${token}`, fetch: scripted })} />
        </ToastProvider>
      </I18nProvider>
    </StrictMode>,
  );
  void driveCapture("web", request);
}
