// The auth gate over the unit-018 app (login-auth-gate.md): no token -> Login;
// token -> the authenticated App wired with a token-carrying client. The token is
// persisted in sessionStorage (survives a reload within the tab, cleared on close);
// logout and a 401 clear it. A message typed before a 401 is kept, with its files, for the next
// login in the tab (#49, #50); a voluntary log out drops it. `makeClient` is injectable so tests stub the network.

import { CONVERSATION_NOTES_KEY } from "@loopplane/cowork-presentation";
import { useMemo, useState } from "react";

import { ApiClient } from "./api/client";
import { App } from "./App";
import type { Attachment } from "./components/Attachments";
import { Login } from "./components/Login";

const TOKEN_KEY = "loopplane.token";

function defaultMakeClient(token: string): ApiClient {
  return new ApiClient({ authHeader: `Bearer ${token}` });
}

export function AppRoot({
  makeClient = defaultMakeClient,
}: {
  makeClient?: (token: string) => ApiClient;
} = {}) {
  const [token, setToken] = useState<string | null>(() =>
    sessionStorage.getItem(TOKEN_KEY),
  );
  // True only when the backend refused the token (a 401), not after a voluntary log out.
  const [rejected, setRejected] = useState(false);
  // The message the person had typed when the token was refused, in memory only.
  const [keptDraft, setKeptDraft] = useState("");
  const [keptFiles, setKeptFiles] = useState<Attachment[]>([]);
  const client = useMemo(
    () => (token === null ? null : makeClient(token)),
    [token, makeClient],
  );

  // What this device noted about the conversations (when each ran, how it ended) belongs to
  // the person who was logged in; the next one starts with none. The token goes with the tab but
  // the notes do not, so a login clears them too, before the new person's notes are read.
  function forgetConversationNotes() {
    try {
      localStorage.removeItem(CONVERSATION_NOTES_KEY);
    } catch {
      // Storage may be unavailable; the notes are optional.
    }
  }

  function login(next: string) {
    forgetConversationNotes();
    sessionStorage.setItem(TOKEN_KEY, next);
    setRejected(false);
    setToken(next);
  }

  function logout(wasRejected = false, draft = "", files: Attachment[] = []) {
    sessionStorage.removeItem(TOKEN_KEY);
    forgetConversationNotes();
    setRejected(wasRejected);
    setKeptDraft(wasRejected ? draft : "");
    setKeptFiles(wasRejected ? files : []);
    setToken(null);
  }

  if (token === null || client === null) {
    return (
      <Login
        onSubmit={login}
        rejected={rejected}
        messageKept={rejected && keptDraft.trim() !== ""}
      />
    );
  }

  // Log out lives in the app's own sidebar footer, inside the shell, so it never sits
  // above the layout and pushes it past the viewport.
  return (
    <App
      client={client}
      initialDraft={keptDraft}
      initialAttachments={keptFiles}
      onUnauthorized={(draft, files) => logout(true, draft, files)}
      onLogout={() => logout()}
    />
  );
}
