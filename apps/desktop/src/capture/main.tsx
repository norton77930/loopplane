// Capture entry for the desktop renderer (issue #72): the real App over a stub
// preload facade fed from fixture data. Served only by `npm run capture`.

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { driveCapture, readCaptureRequest } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/driver";
import { seedConversationNotes } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/player";
import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import { createTransportFromWindow } from "../sidecar";
import "../styles.css";
import { fixtureDesktopApi } from "./fixtureDesktopApi";

const request = readCaptureRequest("desktop");
seedConversationNotes(request.fix.conversations, { folders: true });
// `lists=loading|failed` in the address captures the lists before they were read (#107).
const lists = new URLSearchParams(location.search).get("lists");
window.loopplaneDesktop = fixtureDesktopApi(
  request.fix,
  request.state.run?.(request.fix),
  request.state.unbound === true,
  lists === "loading" || lists === "failed" ? lists : undefined,
);

const root = document.getElementById("root");
const transport = createTransportFromWindow();
if (root) {
  createRoot(root).render(
    <StrictMode>
      <DesktopI18nProvider>
        <App transport={transport} initialPhase="starting" />
      </DesktopI18nProvider>
    </StrictMode>,
  );
  // The panel stays as it opens: the step of the `empty` state closes it, and the lists are in it.
  void driveCapture("desktop", lists ? { ...request, state: { ...request.state, then: undefined } } : request);
}
