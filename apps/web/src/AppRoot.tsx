// The auth gate over the unit-018 app (login-auth-gate.md): no token -> Login;
// token -> the authenticated App wired with a token-carrying client. The token is
// persisted in sessionStorage (survives a reload within the tab, cleared on close);
// logout and a 401 clear it. A message typed before a 401 is kept, with its files, for the next
// login in the tab (#49, #50); a voluntary log out drops it. `makeClient` is injectable so tests stub the network.

import { CONVERSATION_NOTES_KEY } from "@loopplane/cowork-presentation";
import { useEffect, useMemo, useRef, useState } from "react";

import { ApiClient, ApiError } from "./api/client";
import { App } from "./App";
import type { Attachment } from "./components/Attachments";
import { Login } from "./components/Login";

const TOKEN_KEY = "loopplane.token";
const CHECK_TIMEOUT_MS = 10_000;

function defaultMakeClient(token: string): ApiClient {
  return new ApiClient({ authHeader: `Bearer ${token}` });
}

/** Whether a request header can carry the token; `fetch` throws for one that it cannot. */
function fitsInHeader(token: string): boolean {
  try {
    new Headers({ authorization: `Bearer ${token}` });
    return true;
  } catch {
    return false;
  }
}

export function AppRoot({
  makeClient = defaultMakeClient,
}: {
  makeClient?: (token: string) => ApiClient;
} = {}) {
  const [token, setToken] = useState<string | null>(() =>
    sessionStorage.getItem(TOKEN_KEY),
  );
  // Why the login card is back: the backend refused the token (a 401, not a voluntary log
  // out), or the host could not be reached at log in.
  const [cardError, setCardError] = useState<"rejected" | "unreachable" | null>(null);
  const [checking, setChecking] = useState(false);
  // Drops the check under way, if any: its timer stops and its answer is ignored.
  const dropCheck = useRef<(() => void) | null>(null);
  useEffect(() => () => dropCheck.current?.(), []);
  // The message the person had typed when the token was refused, in memory only.
  const [keptDraft, setKeptDraft] = useState("");
  const [keptFiles, setKeptFiles] = useState<Attachment[]>([]);
  // Counts the log ins and the voluntary log outs. A request can be refused long after it was
  // sent; when its number is old, the refusal says nothing about the person who is here now.
  // A refusal does not raise it: the send refused next still has a message to keep (#49).
  const signIn = useRef(0);
  const client = useMemo(
    () => (token === null ? null : makeClient(token)),
    [token, makeClient],
  );

  // An older version kept the notes in localStorage, for every tab: nothing reads them now.
  useEffect(() => {
    try {
      localStorage.removeItem(CONVERSATION_NOTES_KEY);
    } catch {
      // Storage may be unavailable; then nothing was kept there.
    }
  }, []);

  // What this tab noted about the conversations (when each ran, how it ended) belongs to
  // the person who was logged in; the next one starts with none. A login clears the notes too,
  // before the new person's are read.
  function forgetConversationNotes() {
    try {
      sessionStorage.removeItem(CONVERSATION_NOTES_KEY);
    } catch {
      // Storage may be unavailable; the notes are optional.
    }
  }

  function login(next: string) {
    signIn.current += 1;
    forgetConversationNotes();
    sessionStorage.setItem(TOKEN_KEY, next);
    setCardError(null);
    setToken(next);
  }

  // #85: try the token once before showing the app, so that a refused one, or a host that
  // cannot be reached, is said on the card.
  function checkThenLogin(next: string) {
    if (dropCheck.current !== null) return;
    if (!fitsInHeader(next)) {
      setCardError("rejected");
      return;
    }
    setCardError(null);
    setChecking(true);
    const drop = () => {
      clearTimeout(timer);
      dropCheck.current = null;
    };
    // Only the first of the answer and the time limit counts.
    const settle = (outcome: () => void) => {
      if (dropCheck.current !== drop) return;
      drop();
      setChecking(false);
      outcome();
    };
    const timer = setTimeout(() => settle(() => setCardError("unreachable")), CHECK_TIMEOUT_MS);
    dropCheck.current = drop;
    makeClient(next)
      .listSessions()
      .then(
        () => settle(() => login(next)),
        (error: unknown) =>
          settle(() => {
            // An error that is not an ApiError means the request got no answer; 502 to 504
            // come from a proxy in front of a host that is down.
            const status = error instanceof ApiError ? error.status : null;
            if (status === 401) setCardError("rejected");
            else if (status === null || [502, 503, 504].includes(status)) setCardError("unreachable");
            else login(next);
          }),
      );
  }

  function logout(wasRejected = false, draft = "", files: Attachment[] = []) {
    if (!wasRejected) signIn.current += 1;
    sessionStorage.removeItem(TOKEN_KEY);
    forgetConversationNotes();
    setCardError(wasRejected ? "rejected" : null);
    setKeptDraft(wasRejected ? draft : "");
    setKeptFiles(wasRejected ? files : []);
    setToken(null);
  }

  if (token === null || client === null) {
    return (
      <Login
        onSubmit={checkThenLogin}
        rejected={cardError === "rejected"}
        unreachable={cardError === "unreachable"}
        checking={checking}
        messageKept={keptDraft.trim() !== ""}
      />
    );
  }

  const own = signIn.current;
  // Log out lives in the app's own sidebar footer, inside the shell, so it never sits
  // above the layout and pushes it past the viewport.
  return (
    <App
      client={client}
      initialDraft={keptDraft}
      initialAttachments={keptFiles}
      onUnauthorized={(draft, files) => {
        if (signIn.current === own) logout(true, draft, files);
      }}
      onLogout={() => logout()}
    />
  );
}
