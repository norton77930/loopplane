// Capture entry for the web app (issue #72): the real AppRoot, signed in, over a
// scripted fetch fed from fixture data. Served only by `npm run capture`.

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { driveCapture, readCaptureRequest } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/driver";
import { seedConversationNotes } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/player";
import { LONG_CONVERSATION_TITLE, OLD_CONVERSATION_TITLE, OTHER_CONVERSATION_TITLE } from "../../../../packages/cowork-presentation/src/__fixtures__/oldConversation";
import { ApiClient } from "../api/client";
import { AppRoot } from "../AppRoot";
import { ToastProvider } from "../components/Toast";
import { I18nProvider } from "../i18n/i18n";
import { initTheme } from "../theme/theme";
import "../styles.css";
import { fixtureFetch, OLD_INDEX } from "./fixtureFetch";

const request = readCaptureRequest("web");
const { conversations } = request.fix;
if (request.state.old) {
  // The fixture has the earlier conversation's title on its third one, which gives way.
  conversations[2]!.title = OTHER_CONVERSATION_TITLE[request.lang];
  // The driver opens it by this title, too.
  if (request.state.fork?.longTitle) OLD_CONVERSATION_TITLE[request.lang] = LONG_CONVERSATION_TITLE[request.lang];
  const ended = request.state.old !== "empty" && !request.state.fork?.cutOff;
  Object.assign(conversations[OLD_INDEX]!, { title: OLD_CONVERSATION_TITLE[request.lang], state: ended ? "completed" : "" });
}
seedConversationNotes(request.fix.conversations, { folders: false, storage: sessionStorage });
const scripted = fixtureFetch(request.fix, request.state.run?.(request.fix), { old: request.state.old, reopen: request.state.reopen, fork: request.state.fork, lang: request.lang });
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
