import {
  ActivityColumn,
  ApprovalDock,
  InspectionFoot,
  inspectionFootItems,
  IconRail,
  QuestionDock,
  ReadOnlyStrip,
  TranscriptNote,
  chatRunState,
  useConversationNotes,
  useConversationPanel,
  useRunNotes,
  type RunState,
} from "@loopplane/cowork-presentation";
import { useEffect, useMemo, useRef, useState } from "react";

import type { ApprovalDecision } from "./api/client";
import type {
  AgentControlProjection,
  ModelInfo,
  MonthlyCostView,
  SessionCostView,
  SessionMessagesView,
  SessionSummary,
} from "./api/types";
import { AppShell } from "./components/AppShell";
import { Attachments, type Attachment } from "./components/Attachments";
import { ChatHeader } from "./components/ChatHeader";
import { CapabilitySettingsView } from "./components/CapabilitySettingsView";
import { Composer } from "./components/Composer";
import { ErrorBanner } from "./components/ErrorBanner";
import { FollowUpSuggestions } from "./components/FollowUpSuggestions";
import { InspectionPanel } from "./components/InspectionPanel";
import { LanguageSwitcher } from "./components/LanguageSwitcher";
import { MessageList } from "./components/MessageList";
import { ModelSelector } from "./components/ModelSelector";
import { SessionNotice, type SessionNoticeKind } from "./components/SessionNotice";
import { Sidebar } from "./components/Sidebar";
import { ThemeToggle } from "./components/ThemeToggle";
import { useToast } from "./components/Toast";
import {
  deriveFollowUpSuggestions,
  followUpSuggestionStaleKey,
} from "./followUpSuggestions";
import { useTranslation } from "./i18n/i18n";
import {
  createWebPresentationHost,
  type ForkRefusal,
  type ReopenRefusal,
  type WebPresentationHost,
  type WebPresentationHostOptions,
} from "./presentation-host";
import { isUntouchedBranch, newFromHere } from "./forking";
import { noticeOfRefusal, openedAgain } from "./reopening";
import {
  approvalDecided,
  chatFromMessages,
  errored,
  initialState,
  lastRunOpen,
  lastRunOver,
  questionAnswered,
  recordedMessages,
  recordedPosition,
  reduce,
  runSettled,
  shownPosition,
  streamOpened,
  userPrompt,
  wasAlreadyRead,
  type ChatState,
} from "./state/chat";
import { runOutcome } from "./lib/runOutcome";
import {
  byRecentActivity,
  chooseActiveAfterDelete,
  loadPreferredModel,
  savePreferredModel,
  titleFromPrompt,
  titleOf,
} from "./state/sessions";

// The live session this tab opened, written only while the page unloads (pagehide) and
// released by the next page load in the same tab. A duplicated tab copies sessionStorage
// while the original page is still alive, so it never finds — and never ends — that run.
const LIVE_SESSION_KEY = "loopplane.liveSession";

/** The read that a conversation's first event stream follows. */
interface ReadBefore {
  view: SessionMessagesView;
  /** The number of the read (`readCount`), to tell whether it is still the one shown. */
  read: number;
}

/** A message on its way: what was written, the files that left the composer with it, and their names. */
interface Message {
  prompt: string;
  sent: Attachment[];
  files?: string[];
}

/** A message that waits for its conversation to be opened again. */
interface Opening {
  id: string;
  message: Message;
  at: number;
  /** Ends with whether the server may hold the conversation open for this tab. */
  held: Promise<boolean>;
}

/** The composer's files with those of a message that did not go, once and ahead of the rest. */
function withReturned(sent: Attachment[], current: Attachment[]): Attachment[] {
  return [...sent, ...current.filter((item) => !sent.includes(item))];
}

export function App({
  host: injectedHost,
  client,
  transport,
  onUnauthorized,
  onLogout,
  initialDraft = "",
  initialAttachments = [],
}: WebPresentationHostOptions & {
  host?: WebPresentationHost;
  /** The token was refused; `draft` is the message the person had typed and `files` what was
   *  attached, kept for the next login. */
  onUnauthorized?: (draft: string, files: Attachment[]) => void;
  /** A message kept from before a refused token, put back in the composer. */
  initialDraft?: string;
  /** Its files, and any others that were in the composer. */
  initialAttachments?: Attachment[];
  /** When wired, the sidebar footer offers Log out inside the shell. */
  onLogout?: () => void;
}) {
  const [state, setState] = useState(initialState);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  // The list as it was last read as a whole: `sessions` holds only the matches during a search.
  const [listed, setListed] = useState<SessionSummary[]>([]);
  const listReads = useRef(0);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [showInspect, setShowInspect] = useState(false);
  // The question the person closed with Escape without answering it (the run is still waiting).
  const [closedQuestionId, setClosedQuestionId] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const conversationPanel = useConversationPanel();
  // The tab's own: a log in or out in another tab leaves them alone (#86).
  const conversationNotes = useConversationNotes(sessionStorage);
  const { notes } = conversationNotes;
  const [selectedModel, setSelectedModel] = useState<string | null>(() =>
    loadPreferredModel(),
  );
  // Null is the server's own default, which has no name; undefined is one this tab does not know.
  const [sessionModel, setSessionModel] = useState<string | null | undefined>(undefined);
  // The host's models, as the model selector loaded them: what each one is called.
  const [modelCatalog, setModelCatalog] = useState<ModelInfo[]>([]);
  const [attachments, setAttachments] = useState<Attachment[]>(initialAttachments);
  const latestAttachments = useRef(initialAttachments);
  useEffect(() => {
    latestAttachments.current = attachments;
  }, [attachments]);
  const [composerDraft, setComposerDraft] = useState(initialDraft);
  const latestDraft = useRef(initialDraft);
  useEffect(() => {
    latestDraft.current = composerDraft;
  }, [composerDraft]);
  // Undefined after a conversation was chosen in the list: the focus stays there.
  const [composerFocusToken, setComposerFocusToken] = useState<number | undefined>(0);
  const focusComposer = () => setComposerFocusToken((current) => (current ?? 0) + 1);
  const [dismissedSuggestions, setDismissedSuggestions] = useState<string[]>([]);
  const [agentControls, setAgentControls] =
    useState<AgentControlProjection | null>(null);
  const [agentControlsLoading, setAgentControlsLoading] = useState(false);
  const [agentControlsFailed, setAgentControlsFailed] = useState(false);
  const [permissionModeDraft, setPermissionModeDraft] = useState<string | null>(
    null,
  );
  const [sessionCost, setSessionCost] = useState<SessionCostView | null>(null);
  // The server counts a conversation's cost anew each time it is opened again.
  const [sinceReopened, setSinceReopened] = useState(false);
  const costCount = useRef(0);
  const onlyRead = useRef(false);
  const [monthlyCost, setMonthlyCost] = useState<MonthlyCostView | null>(null);
  const [sessionCostLoading, setSessionCostLoading] = useState(false);
  const [monthlyCostLoading, setMonthlyCostLoading] = useState(false);
  const [sessionCostFailed, setSessionCostFailed] = useState(false);
  const [monthlyCostFailed, setMonthlyCostFailed] = useState(false);
  const sessionId = useRef<string | null>(null);
  // The server holds a session open (and the caller's run slot with it) until it is
  // cancelled, so the tab tracks the one it opened and releases it before leaving it.
  const ownedSession = useRef<string | null>(null);
  const pendingRelease = useRef<Promise<void>>(Promise.resolve());
  const releasedOnStartup = useRef<string | null>(null);
  const pendingPrompt = useRef("");
  const [notice, setNotice] = useState<SessionNoticeKind | null>(null);
  // Why the last Fork made no branch. It is about nothing else, so neither the run nor the composer
  // depends on it.
  const [forkNotice, setForkNotice] = useState<ForkRefusal | "ended" | "disconnected" | null>(null);
  // The Fork whose branch takes the page. None once the person left the conversation, went on in it
  // or opened the settings: what an earlier one brings then is only listed.
  const forkingNow = useRef<object | null>(null);
  const reading = useRef(false);
  const streamUnsubscribe = useRef<(() => void) | null>(null);
  // The session whose event stream the server ended cleanly (not an error, not our own
  // unsubscribe). The server ends it when the session closes, so no terminal event can
  // follow on it; on its own it is no proof the run ended, so it never settles one.
  const streamClosed = useRef<string | null>(null);
  // Counts the submits this tab sent. A submit answers when its run is over, which can be
  // after the next message went out; only the latest submit's answer may settle the run shown.
  const submitCount = useRef(0);
  const [host] = useState(() => injectedHost ?? createWebPresentationHost({ client, transport }));
  const settingsButtonRef = useRef<HTMLButtonElement>(null);
  const inspectButtonRef = useRef<HTMLButtonElement>(null);
  const { notify } = useToast();
  const { t, locale } = useTranslation();
  const [loadingSessions, setLoadingSessions] = useState(true);
  // How the conversation is drawn: as one followed here, or as an earlier one.
  const [stage, setStage] = useState<"live" | "loading" | "earlier">("live");
  // Whether the server holds it open is another matter: a stopped one is drawn as before. The next
  // message opens a closed one again.
  const [closed, setClosed] = useState(false);
  const closedNow = useRef(false);
  // Without records it cannot be opened again. The same for the whole server; null until known.
  const serverStores = useRef<boolean | null>(null);
  const storesAsked = useRef(false);
  // Drawn on top of the conversation, which itself stays as it is until the server has answered.
  const [opening, setOpening] = useState<Opening | null>(null);
  const openingNow = useRef<Opening | null>(null);
  const openingCount = useRef(0);
  // An opening the server may still carry out after nobody waits for it any more.
  const openingLeft = useRef<string | null>(null);
  // The server could not be reached to open it. There is no stream to follow again.
  const [openingFailed, setOpeningFailed] = useState(false);
  // Why a conversation that was opened has no words to show, when it has none.
  const [transcriptNote, setTranscriptNote] = useState<"failed" | "empty" | "not-stored" | null>(null);
  // Counts what was opened: an answer to an earlier read, or one from before a new chat, is dropped.
  const readCount = useRef(0);
  // The time of the last record read of the conversation shown (ms).
  const readUntil = useRef<number | null>(null);
  // Whether this tab has sent a message since that read.
  const sentSinceRead = useRef(false);
  // The last stream the server ended, and what this tab had sent when it was opened.
  const [endedStream, setEndedStream] = useState<{ id: string; sent: number } | null>(null);
  // The conversation whose Stop is on its way: its stream ends, and the answer closes the run.
  const stopping = useRef<string | null>(null);
  // The last run of a conversation that was read goes on whatever happened to the connection, and
  // the server takes no message during a run: then nothing can be sent, and Retry is the way on.
  const readRunOpen = readUntil.current !== null && lastRunOpen(state);
  const busy = state.status === "running" || readRunOpen || opening !== null;
  const busyNow = useRef(false);
  useEffect(() => {
    busyNow.current = busy;
  }, [busy]);
  const releasedSessions = useRef(new Set<string>());
  // A new transcript for each conversation opened: it starts at its end, wherever the last one was left.
  const [transcriptKey, setTranscriptKey] = useState(0);

  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // `draft` is what the composer holds now; a send that failed passes its own message and files.
  // A refused token is passed on after this view is gone too: when the event stream hears of it
  // first, the message of the send refused after it is still to be kept (#49).
  function fail(error: unknown, draft = latestDraft.current, sent: Attachment[] = []) {
    // Web-only auth status remains classified by the host; the UI owns only its safe outcome.
    if (host.isUnauthorized(error)) leaveForLogin(draft, sent);
    else if (mounted.current) setState(errored);
  }

  // The composer goes away with this view. An upload that is still running cannot end in the
  // next one, so only the finished ones are kept.
  function leaveForLogin(draft: string, sent: Attachment[] = []) {
    const waiting = openingNow.current?.message;
    const files = withReturned(waiting?.sent ?? sent, latestAttachments.current);
    onUnauthorized?.(waiting?.prompt ?? draft, files.filter((item) => item.status === "done"));
  }

  function readEvents(id: string, before?: ReadBefore) {
    if (reading.current) return;
    reading.current = true;
    streamClosed.current = null;
    setState(streamOpened);
    const sent = submitCount.current;
    let failed = false;
    streamUnsubscribe.current = host.subscribeProgress(
      id,
      (event) => {
        // The stream can start with what was already read.
        const until = readUntil.current;
        const sentSince = sentSinceRead.current;
        setState((current) => (until !== null && wasAlreadyRead(current, event, until, sentSince) ? current : reduce(current, event)));
      },
      (error) => {
        failed = true;
        reading.current = false;
        streamUnsubscribe.current = null;
        if (!host.isNotFound(error)) fail(error);
        // Closed between the read and the stream: what was read is all there is.
        else if (before && before.read === readCount.current) showRead(id, { ...before.view, open: false });
        // Closed before the connection was retried: the records say how it went on.
        else if (readUntil.current !== null) void readConversation(id, { again: true });
        else markClosed(id);
      },
      () => {
        reading.current = false;
        streamUnsubscribe.current = null;
        streamClosed.current = id;
        if (!failed) setEndedStream({ id, sent });
      },
    );
  }

  function stopFollowing() {
    streamUnsubscribe.current?.();
    streamUnsubscribe.current = null;
    reading.current = false;
  }

  function setHeld(open: boolean) {
    closedNow.current = !open;
    setClosed(!open);
  }

  // The server does not hold the conversation open any more. The next message opens it again,
  // unless the server keeps no records.
  function markClosed(id: string) {
    if (ownedSession.current === id) ownedSession.current = null;
    if (sessionId.current !== id) return;
    setHeld(false);
    if (serverStores.current === false) setNotice("ended");
    else if (serverStores.current === null) void askStores(id);
  }

  async function askStores(id: string) {
    if (storesAsked.current) return;
    storesAsked.current = true;
    try {
      serverStores.current = (await host.readMessages(id)).stored;
    } catch {
      return; // the server's answer to the next message will say it
    }
    if (!serverStores.current && closedNow.current && !openingNow.current) setNotice("ended");
  }

  // End a session this tab opened without deleting it: its history stays readable. The next
  // open waits for the release so it does not race the slot the release is freeing.
  function release(id = ownedSession.current) {
    if (!id) return;
    if (ownedSession.current === id) ownedSession.current = null;
    releasedSessions.current.add(id);
    pendingRelease.current = pendingRelease.current
      .then(() => host.cancel(id))
      .then(
        () => undefined,
        () => undefined,
      );
  }

  async function ensureSession(): Promise<{ id: string; opened: boolean }> {
    if (sessionId.current) return { id: sessionId.current, opened: false };
    const model = selectedModel;
    await pendingRelease.current;
    const { session_id } = await host.openSession(model ?? undefined);
    ownedSession.current = session_id;
    sessionId.current = session_id;
    setSessionModel(model ?? undefined);
    setActiveId(session_id);
    void readEvents(session_id);
    return { id: session_id, opened: true };
  }

  // 030 rename API, used once for a conversation this tab just opened (so no user title exists).
  async function nameSession(id: string, prompt: string) {
    const title = titleFromPrompt(prompt);
    if (!title) return;
    try {
      await host.renameSession(id, title);
    } catch {
      return; // naming is a convenience; a failure stays silent
    }
    void refreshSessions();
  }

  // Take back an optimistic user line whose message never reached the server, with the ending of a
  // run that did not begin.
  function withdrawPrompt(prompt: string, previous: ChatState["status"]) {
    setState((current) => {
      const start = current.entries.map((entry) => entry.kind).lastIndexOf("user");
      const last = current.entries[start];
      const entries =
        last?.kind === "user" && last.text === prompt ? current.entries.slice(0, start) : current.entries;
      const status = previous === "error" || previous === "running" ? "idle" : previous;
      return { ...current, entries, status };
    });
  }

  // Goes with giving the text back: the files return to the composer, once, ahead of any added
  // since, and the line that stays in the transcript names none.
  function returnFiles(sent: Attachment[], names: string[] | undefined) {
    if (!names) return;
    setAttachments((current) => withReturned(sent, current));
    setState((current) => ({
      ...current,
      entries: current.entries.map((entry) =>
        entry.kind === "user" && entry.files === names ? { ...entry, files: undefined } : entry,
      ),
    }));
  }

  async function refreshAgentControls(id = sessionId.current) {
    if (!id) {
      setAgentControls(null);
      setAgentControlsFailed(false);
      return;
    }
    setAgentControlsLoading(true);
    try {
      const projection = await host.getAgentControls(id);
      if (sessionId.current === id) {
        setAgentControls(projection);
        setAgentControlsFailed(false);
      }
    } catch {
      if (sessionId.current === id) {
        setAgentControls(null);
        setAgentControlsFailed(true);
      }
    } finally {
      if (sessionId.current === id) setAgentControlsLoading(false);
    }
  }

  function clearSessionCost() {
    costCount.current += 1;
    setSessionCost(null);
    setSessionCostLoading(false);
    setSessionCostFailed(false);
  }

  async function refreshSessionCost(id = sessionId.current) {
    // That of an earlier conversation would count from its last reopening, which nothing here says.
    if (!id || onlyRead.current) {
      clearSessionCost();
      return;
    }
    const count = costCount.current;
    const current = () => sessionId.current === id && count === costCount.current;
    setSessionCostLoading(true);
    try {
      const cost = await host.getSessionCost(id);
      if (current()) {
        setSessionCost(cost);
        setSessionCostFailed(false);
      }
    } catch {
      if (current()) {
        setSessionCost(null);
        setSessionCostFailed(true);
      }
    } finally {
      if (current()) setSessionCostLoading(false);
    }
  }

  async function refreshMonthlyCost() {
    setMonthlyCostLoading(true);
    try {
      setMonthlyCost(await host.getMonthlyCost());
      setMonthlyCostFailed(false);
    } catch {
      setMonthlyCost(null);
      setMonthlyCostFailed(true);
    } finally {
      setMonthlyCostLoading(false);
    }
  }

  function refreshCosts(id = sessionId.current) {
    void refreshSessionCost(id);
    void refreshMonthlyCost();
  }

  async function send(prompt: string, { afterConflict = false } = {}) {
    // One message at a time: another opening would take the place of this one, and its message with it.
    if (!prompt.trim() || openingNow.current) return;
    forkingNow.current = null;
    setNotice(null);
    setForkNotice(null);
    setOpeningFailed(false);
    const sent = attachments.filter((item) => item.status === "done" && item.reference);
    // The message names what goes with it.
    const message: Message = { prompt, sent, files: sent.length > 0 ? sent.map((item) => item.name) : undefined };
    // The files leave the composer as the message that shows them appears. What is still there
    // (a failed upload, anything attached from now on) is not part of it.
    setAttachments((current) => current.filter((item) => !sent.includes(item)));
    if (sessionId.current && closedNow.current) {
      await openAndSend(sessionId.current, message, afterConflict);
      return;
    }

    sentSinceRead.current = true;
    setState((current) => userPrompt(current, prompt, undefined, message.files));
    let id: string;
    try {
      const ensured = await ensureSession();
      id = ensured.id;
      if (ensured.opened) void nameSession(id, prompt);
    } catch (error) {
      // The message never reached the server: keep it once, in the composer.
      returnFiles(sent, message.files);
      setComposerDraft(prompt);
      if (host.isConflict(error)) {
        withdrawPrompt(prompt, state.status);
        pendingPrompt.current = prompt;
        setNotice(afterConflict ? "busy" : "conflict");
      } else {
        setState(lastRunOver);
        fail(error, prompt, sent);
      }
      return;
    }
    await submit(id, message, { afterConflict });
  }

  /** `opened`: the conversation was opened again for this very message. */
  async function submit(id: string, message: Message, { afterConflict = false, opened = false } = {}) {
    const { prompt, sent, files } = message;
    const uploads = sent.map((item) => ({ reference: item.reference as string }));
    const includesNonImage = sent.some((item) => !item.mediaType?.startsWith("image/"));
    // The message was not accepted: the page is as before it was sent.
    const giveBack = () => {
      returnFiles(sent, files);
      setComposerDraft(prompt);
      if (sessionId.current === id) withdrawPrompt(prompt, state.status);
    };
    const stopped = () => sessionId.current === id && (closedNow.current || stopping.current === id);
    let submitted: number | null = null;
    try {
      if (includesNonImage) {
        const projection = await host.getAgentControls(id);
        if (sessionId.current === id) {
          setAgentControls(projection);
          setAgentControlsFailed(false);
        }
        if (sessionId.current !== id || stopped()) {
          giveBack();
          return;
        }
        if (!projection.actions.includes("attach_non_image_upload")) {
          throw new Error("upload reference unavailable");
        }
      }

      // The run is about to start: read the conversation's cost now so the inspection foot
      // does not wait for the submit to resolve (the refresh after it stays).
      void refreshSessionCost(id);
      submitted = ++submitCount.current;
      const result =
        permissionModeDraft || uploads.length > 0
          ? await host.submit(id, prompt, {
              ...(permissionModeDraft
                ? { permissionMode: permissionModeDraft }
                : {}),
              ...(uploads.length > 0 ? { uploads } : {}),
            })
          : await host.submit(id, prompt);
      if (submitted !== submitCount.current) return;
      settleFromOutcome(id, result);
      setPermissionModeDraft(null);
      void refreshAgentControls(id);
      refreshCosts(id);
      void refreshSessions();
    } catch (error) {
      // About a run that was stopped, and by now another message may be on its way.
      if (submitted !== null && submitted !== submitCount.current) return;
      // Stopped while its files were checked: nothing was sent.
      if (submitted === null && stopped() && !host.isUnauthorized(error)) {
        giveBack();
        return;
      }
      if (host.isNotFound(error) && (opened || !stopped())) {
        // The server closed the conversation meanwhile: open it again, once for each message.
        if (sessionId.current === id && !opened) {
          setHeld(false);
          withdrawPrompt(prompt, state.status);
          await openAndSend(id, message, afterConflict);
          return;
        }
        giveBack();
        if (sessionId.current === id) refuse("ended", message, afterConflict);
        return;
      }
      if (stopped() && !host.isUnauthorized(error)) return;
      returnFiles(sent, files);
      setComposerDraft(prompt);
      setState(lastRunOver);
      fail(error, prompt, sent);
    }
  }

  // Send into a conversation the server does not hold open (ADR 0029 D2). Until it has answered,
  // the message is all that changes on the page.
  async function openAndSend(id: string, message: Message, afterConflict: boolean) {
    // What is still under way is about the time before: the stopped run's answer, its stream, a read.
    submitCount.current += 1;
    readCount.current += 1;
    openingCount.current += 1;
    stopFollowing();
    const shownModel = activeModel;
    // The first message in a branch starts it: nobody was in there before.
    const start = isUntouchedBranch(activeSession, state.entries);
    const answer = pendingRelease.current.then(() => {
      if (openingNow.current !== run) return null;
      openingLeft.current = id;
      return host.reopenSession(id);
    });
    const run: Opening = {
      id,
      message,
      at: Date.now(),
      // Without an answer of its own the server may have opened it all the same.
      held: answer.then(
        (reopened) => reopened !== null,
        (error) => host.refusalToReopen(error) === null && !host.isUnauthorized(error),
      ),
    };
    openingNow.current = run;
    setOpening(run);
    setState((current) => (current.status === "error" ? { ...current, status: "idle" } : current));

    let model: string | null;
    try {
      const reopened = await answer;
      if (openingNow.current !== run || !reopened) return;
      model = reopened.model ?? null;
    } catch (error) {
      if (openingNow.current !== run) return;
      openingNow.current = null;
      openingLeft.current = null;
      setOpening(null);
      giveMessageBack(message);
      const refusal = host.refusalToReopen(error);
      if (refusal) refuse(refusal, message, afterConflict);
      else if (host.isUnauthorized(error)) leaveForLogin(message.prompt, message.sent);
      else {
        // It may be open on the server, so leaving it releases it.
        ownedSession.current = id;
        setOpeningFailed(true);
      }
      return;
    }

    openingNow.current = null;
    openingLeft.current = null;
    ownedSession.current = id;
    setOpening(null);
    setHeld(true);
    setStage("live");
    onlyRead.current = false;
    sentSinceRead.current = true;
    setSessionModel(model);
    clearSessionCost();
    setSinceReopened(!start);
    const at = Date.now();
    const nameOf = (modelId: string) => modelCatalog.find((each) => each.id === modelId)?.label || modelId;
    // The server's token count starts anew with the cost beside it.
    setState((current) => ({
      ...userPrompt(current, message.prompt, at, message.files, openedAgain(at, model, shownModel, nameOf, start)),
      usage: initialState.usage,
    }));
    void readEvents(id);
    // The server knows of it once it has recorded the message; the list is read again after the run.
    setSessions((current) => [
      ...current.filter((each) => each.session_id === id).map((each) => ({ ...each, last_active_at: new Date(at).toISOString() })),
      ...current.filter((each) => each.session_id !== id),
    ]);
    await submit(id, message, { afterConflict, opened: true });
  }

  // In front of what was typed meanwhile.
  function giveTextBack(prompt: string) {
    setComposerDraft((current) => (current ? `${prompt}\n\n${current}` : prompt));
  }

  function giveMessageBack({ prompt, sent }: Message) {
    giveTextBack(prompt);
    setAttachments((current) => withReturned(sent, current));
    focusComposer();
  }

  function refuse(refusal: ReopenRefusal, { prompt }: Message, afterConflict: boolean) {
    pendingPrompt.current = prompt;
    setHeld(false);
    setNotice(noticeOfRefusal(refusal, afterConflict));
    if (refusal === "ended") {
      ownedSession.current = null;
      void refreshSessions();
    }
  }

  // Nobody waits for the opening any more. It cannot be taken back while it is under way, so what
  // it opens is released as soon as it answers, and the next message waits for that.
  function leaveOpening() {
    const left = openingNow.current;
    if (!left) return;
    openingNow.current = null;
    setOpening(null);
    giveMessageBack(left.message);
    releasedSessions.current.add(left.id);
    pendingRelease.current = pendingRelease.current
      .then(() => left.held)
      .then((held) => (held ? host.cancel(left.id) : undefined))
      .then(
        () => undefined,
        () => undefined,
      )
      .then(() => {
        if (openingLeft.current === left.id) openingLeft.current = null;
      });
  }

  // 409 action: end the user's other live session, then send the pending message once. The
  // slot is host-wide, so when nothing of the user's can be ended, or the open still answers
  // 409, say the server is busy instead of trying again.
  async function endBusySessionAndSend() {
    const text = composerDraft.trim() || pendingPrompt.current;
    if (!text) return;
    forkingNow.current = null;
    const shown = readCount.current;
    setNotice(null);
    setComposerDraft("");
    const candidates: string[] = [];
    if (releasedOnStartup.current) candidates.push(releasedOnStartup.current);
    try {
      for (const listed of byRecentActivity(await host.listSessions())) {
        if (!candidates.includes(listed.session_id)) candidates.push(listed.session_id);
      }
    } catch {
      // Without the list only the remembered session can be tried.
    }
    let ended = false;
    for (const candidate of candidates) {
      if (candidate === sessionId.current) continue; // the one the message is for
      try {
        await host.cancel(candidate);
        ended = true;
        break;
      } catch (error) {
        if (host.isUnauthorized(error)) {
          giveTextBack(text);
          leaveForLogin(text);
          return;
        }
        // 404: that conversation was not live; try the next one.
      }
    }
    // Not into a conversation the person went to meanwhile: it was not meant for that one.
    const left = shown !== readCount.current;
    if (left || !ended) {
      giveTextBack(text);
      if (!left) setNotice("busy");
      return;
    }
    await send(text, { afterConflict: true });
  }

  function attachArtifactReference(reference: string) {
    setComposerDraft((current) =>
      current
        ? `${current}\n\n[artifact: ${reference}]`
        : `[artifact: ${reference}]`,
    );
    focusComposer();
  }

  // 031 — regenerate: re-run the last user turn through the existing send path.
  function regenerate() {
    for (let index = state.entries.length - 1; index >= 0; index--) {
      const entry = state.entries[index];
      if (entry.kind === "user") {
        void send(entry.text);
        return;
      }
    }
  }

  async function approve(requestId: string, decision: ApprovalDecision, callId?: string) {
    forkingNow.current = null;
    if (sessionId.current) {
      await host.answerApproval(sessionId.current, requestId, decision);
    }
    // Also keeps a denial on the tool row: the runtime reports it as a plain failure.
    setState((current) => approvalDecided(current, decision, callId));
  }

  async function answer(requestId: string, answers: string[], callId?: string) {
    forkingNow.current = null;
    if (sessionId.current) {
      await host.answerQuestion(sessionId.current, requestId, answers);
    }
    setState((current) => questionAnswered(current, answers, callId));
  }

  // A REST submit answers once its run is over. When the stream did not deliver the
  // run's end (the server closes the stream before the terminal event when a session
  // is cancelled), the answer closes the run instead. A cancelled run on a stream the
  // server ended means the session itself was closed (cancel always closes it).
  function settleFromOutcome(id: string, result: unknown) {
    const outcome = runOutcome(result);
    if (!outcome || sessionId.current !== id) return;
    // While the connection is lost the answer draws no line, but the run is over all the same.
    setState((current) => lastRunOver(runSettled(current, { ...outcome, source: "outcome" })));
    if (outcome.reason === "cancelled" && streamClosed.current === id) markClosed(id);
  }

  async function stop() {
    if (openingNow.current) {
      leaveOpening();
      return;
    }
    const id = sessionId.current;
    if (!id) return;
    // A second press can be answered after the next message has opened the conversation again.
    const before = openingCount.current;
    const outdated = () => openingCount.current !== before;
    stopping.current = id;
    try {
      await host.cancel(id);
    } catch (error) {
      // 404: the server had closed it already, so it is stopped.
      if (!host.isNotFound(error)) {
        if (!outdated()) fail(error);
        return;
      }
    } finally {
      stopping.current = null;
    }
    if (outdated()) return;
    // Cancel also closes the session on the server; there is nothing left to release.
    if (ownedSession.current === id) ownedSession.current = null;
    if (sessionId.current !== id) return;
    // The server confirmed it: the run is stopped and the session closed. Its stream ends
    // without a terminal event, so the confirmation ends the run.
    setState((current) =>
      runSettled(current, { reason: "cancelled", source: "stop", byUser: true }),
    );
    markClosed(id);
    focusComposer();
  }

  function changeModel(model: string | null) {
    setSelectedModel(model);
    savePreferredModel(model);
  }

  async function refreshSessions() {
    // An older list that comes in later would lack what was made since.
    const read = ++listReads.current;
    try {
      const all = await host.listSessions();
      if (read !== listReads.current) return;
      setSessions(all);
      setListed(all);
    } catch {
      if (read === listReads.current) setSessions([]);
    } finally {
      setLoadingSessions(false);
    }
  }

  // 030 — session management: rename + delete, then refresh the list (with a 032 toast).
  async function renameSession(id: string, title: string) {
    try {
      await host.renameSession(id, title);
      notify(t("toast.renamed"));
      void refreshSessions();
    } catch (error) {
      fail(error);
    }
  }

  async function deleteSession(id: string) {
    try {
      await host.deleteSession(id);
    } catch (error) {
      fail(error);
      return;
    }
    notify(t("toast.deleted"));
    conversationNotes.forget(id);
    // The server cancels a live session it deletes; nothing is left to release.
    if (ownedSession.current === id) ownedSession.current = null;
    // Deleting the open session returns the app to an empty/new state (FR-006).
    if (id === activeId || id === sessionId.current) newChat();
    void refreshSessions();
  }

  async function toggleStar(id: string, next: boolean) {
    try {
      await host.setSessionStarred(id, next);
      void refreshSessions();
    } catch (error) {
      fail(error);
    }
  }

  async function searchSessions(query: string) {
    const trimmed = query.trim();
    try {
      if (trimmed) {
        setSessions(await host.searchSessions(trimmed));
        return;
      }
      const read = ++listReads.current;
      const all = await host.listSessions();
      if (read !== listReads.current) return;
      setSessions(all);
      setListed(all);
    } catch (error) {
      fail(error);
    }
  }

  async function bulkDeleteSessions(ids: string[]) {
    try {
      const result = await host.bulkDeleteSessions(ids);
      const deleted = new Set(result.deleted);
      for (const id of result.deleted) conversationNotes.forget(id);
      if (ownedSession.current && deleted.has(ownedSession.current)) ownedSession.current = null;
      if (activeId && deleted.has(activeId)) {
        const fallback = chooseActiveAfterDelete(activeId, sessions, deleted);
        if (fallback) void selectSession(fallback);
        else newChat();
      }
      notify(t("toast.deleted"));
      void refreshSessions();
    } catch (error) {
      fail(error);
    }
  }

  // Fork at a message shown here (ADR 0029 D11): a new conversation with the records up to the end of
  // that run, which is then selected as any other. One at a time.
  async function forkFrom(index: number) {
    const id = sessionId.current;
    if (!id || forkingNow.current) return;
    const mine = {};
    forkingNow.current = mine;
    setForkNotice(null);
    const stillHere = () => forkingNow.current === mine;
    const say = (kind: typeof forkNotice) => {
      if (stillHere()) setForkNotice(kind);
    };
    const { entries } = state;
    try {
      let sequence = shownPosition(entries, index);
      if (sequence === undefined) {
        const view = await host.readMessages(id);
        sequence = recordedPosition(entries, index, recordedMessages(view.items));
        if (!view.stored || sequence === undefined) {
          say(view.stored ? "forkUnfinished" : "forkUnsupported");
          return;
        }
      }
      const forked = await host.forkSession(id, { sequence });
      // The list first: the branch's name, mark and origin come from it.
      await refreshSessions();
      // Without that list, what is known of the branch stands in for its row until the next one.
      setListed((current) => {
        const origin = current.find((each) => each.session_id === id);
        if (!origin || current.some((each) => each.session_id === forked.session_id)) return current;
        const now = new Date().toISOString();
        return [{ ...origin, session_id: forked.session_id, forked_from_session_id: id, starred: false, created_at: now, last_active_at: now }, ...current];
      });
      if (stillHere()) void selectSession(forked.session_id, { focus: true });
    } catch (error) {
      if (host.isNotFound(error)) {
        if (stillHere() && !busyNow.current) refuse("ended", { prompt: "", sent: [] }, false);
        else {
          say("ended");
          void refreshSessions();
        }
      } else if (host.isUnauthorized(error)) {
        if (stillHere()) fail(error);
      } else say(host.refusalToFork(error) ?? "disconnected");
    } finally {
      if (stillHere()) forkingNow.current = null;
    }
  }

  // 032 — retry: clear the error and re-establish the live stream.
  function retry() {
    // Decided on the latest state: the run can have ended since the last render.
    const read = readUntil.current !== null;
    setOpeningFailed(false);
    setState((current) =>
      current.status === "error" ? { ...current, status: read && lastRunOpen(current) ? "running" : "idle" } : current,
    );
    if (sessionId.current && stage === "live" && !closedNow.current) void readEvents(sessionId.current);
  }

  // Starting a new chat ends the previous session (owner decision, F1); the composer draft stays.
  function newChat() {
    forkingNow.current = null;
    setForkNotice(null);
    stopFollowing();
    leaveOpening();
    release();
    setNotice(null);
    setOpeningFailed(false);
    setHeld(true);
    onlyRead.current = false;
    setSinceReopened(false);
    // The box had no focus while a conversation chosen in the list was shown.
    setComposerFocusToken((current) => current ?? 0);
    readCount.current += 1;
    readUntil.current = null;
    setStage("live");
    setTranscriptNote(null);
    sessionId.current = null;
    setActiveId(null);
    setSessionModel(undefined);
    setAgentControls(null);
    setAgentControlsFailed(false);
    setPermissionModeDraft(null);
    clearSessionCost();
    setMonthlyCost(null);
    setMonthlyCostFailed(false);
    setState(initialState);
  }

  // `focus`: put the focus in the message box. A selection in the list leaves it there.
  async function selectSession(id: string, { focus = false } = {}) {
    if (id === activeId) return;
    forkingNow.current = null;
    setForkNotice(null);
    stopFollowing();
    leaveOpening();
    if (ownedSession.current !== id) release();
    setNotice(null);
    setOpeningFailed(false);
    setHeld(true);
    setSinceReopened(false);
    if (focus) focusComposer();
    else setComposerFocusToken(undefined);
    sessionId.current = id;
    setAgentControls(null);
    setAgentControlsFailed(false);
    setPermissionModeDraft(null);
    clearSessionCost();
    setSessionModel(sessions.find((session) => session.session_id === id)?.model ?? undefined);
    setActiveId(id);
    setTranscriptKey((current) => current + 1);
    await readConversation(id);
  }

  // Read a conversation from its records. That does not open it: only one the server already
  // holds open is followed, any other is opened again by the next message in it (ADR 0029 D1/D2).
  // `again`: its stream ended under a run, so what is shown stays until the answer is there. While
  // that run still goes it is not followed again by itself: a server that ends each stream would be
  // asked without end.
  async function readConversation(id: string, { again = false } = {}) {
    const read = ++readCount.current;
    if (!again) {
      setState(initialState);
      setTranscriptNote(null);
      setStage("loading");
    }
    const sent = submitCount.current;
    // One this tab just left is held open until its release is through.
    if (releasedSessions.current.has(id)) await pendingRelease.current;
    if (read !== readCount.current) return;
    let view: SessionMessagesView;
    try {
      view = await host.readMessages(id);
    } catch (error) {
      if (read !== readCount.current) return;
      if (host.isUnauthorized(error)) fail(error);
      else if (host.isNotFound(error)) {
        notify(t("toast.conversationGone"));
        newChat();
        void refreshSessions();
      } else if (again) {
        fail(error);
      } else {
        setTranscriptNote("failed");
        setStage("earlier");
      }
      return;
    }
    if (read !== readCount.current || (again && sent !== submitCount.current)) return;
    if (again && view.open && chatFromMessages(view).status === "running") {
      // Only the connection is gone. What is shown stays, with anything that waits for an answer.
      setState(errored);
      return;
    }
    showRead(id, view);
    void refreshAgentControls(id);
    refreshCosts(id);
    if (view.open) readEvents(id, { view, read });
  }

  function showRead(id: string, view: SessionMessagesView) {
    if (!view.open && ownedSession.current === id) ownedSession.current = null;
    const last = view.items[view.items.length - 1];
    readUntil.current = last ? Date.parse(last.recorded_at) : null;
    sentSinceRead.current = false;
    setState(chatFromMessages(view));
    serverStores.current = view.stored;
    setHeld(view.open);
    onlyRead.current = !view.open;
    if (!view.open) clearSessionCost();
    setStage(view.open ? "live" : "earlier");
    if (!view.stored) setTranscriptNote("not-stored");
    else setTranscriptNote(!view.open && view.items.length === 0 ? "empty" : null);
  }

  // Command-palette @-mentions: skill + tool names from the unit-027 inspection data (029).
  async function loadMentions(query: string): Promise<string[]> {
    try {
      const [skills, tools] = await Promise.all([
        host.inspectSkills(),
        host.inspectTools(),
      ]);
      const names = [...skills.skills.map((s) => s.name), ...tools.map((tool) => tool.name)];
      const needle = query.toLowerCase();
      return names.filter((name) => name.toLowerCase().includes(needle));
    } catch {
      return [];
    }
  }

  useEffect(() => {
    void refreshSessions();
    return () => host.teardown();
  }, [host]);

  // Reload and log out: the session this tab held is released by the next load in the same
  // tab, and by unmounting (log out, or a 401 that logs out).
  useEffect(() => {
    const remembered = sessionStorage.getItem(LIVE_SESSION_KEY);
    if (remembered) {
      sessionStorage.removeItem(LIVE_SESSION_KEY);
      releasedOnStartup.current = remembered;
      release(remembered);
    }
    const onPageHide = () => {
      const held = ownedSession.current ?? openingLeft.current;
      if (held) sessionStorage.setItem(LIVE_SESSION_KEY, held);
    };
    // Restored from the back/forward cache: this page still holds its session.
    const onPageShow = (event: Event) => {
      if ((event as PageTransitionEvent).persisted) sessionStorage.removeItem(LIVE_SESSION_KEY);
    };
    window.addEventListener("pagehide", onPageHide);
    window.addEventListener("pageshow", onPageShow);
    return () => {
      readCount.current += 1;
      forkingNow.current = null;
      window.removeEventListener("pagehide", onPageHide);
      window.removeEventListener("pageshow", onPageShow);
      leaveOpening();
      release();
    };
  }, [host]);

  // Decided on what is drawn, so after every frame the stream still brought. A stream does not say
  // how a run ended when the server closes the conversation, so its records are read once more.
  useEffect(() => {
    if (!endedStream || endedStream.id !== sessionId.current || !readRunOpen) return;
    if (endedStream.sent !== submitCount.current || stopping.current === endedStream.id) return;
    void readConversation(endedStream.id, { again: true });
  }, [endedStream]);

  // What this device last saw of how a conversation's run ended: the list shows it for the
  // conversations that are not open, where no run is being watched.
  const runState = chatRunState(state);
  useRunNotes(conversationNotes, activeId, runState, { enabled: stage === "live" });

  const pendingApproval = state.pendingApproval;
  const pendingQuestion = state.pendingQuestion;
  // What waits for the person sits at the top of the activity column; while settings is open
  // and the column is not drawn, the shell shows it above the settings screen instead.
  const waitingBlock = pendingApproval ? (
    <ApprovalDock
      toolName={pendingApproval.toolName}
      input={pendingApproval.inputSummary}
      askedAt={pendingApproval.askedAt}
      onDecide={(decision) => void approve(pendingApproval.requestId, decision, pendingApproval.callId)}
      onStopRun={() => void stop()}
    />
  ) : pendingQuestion && closedQuestionId === pendingQuestion.requestId ? (
    // Closing the question does not answer it: the run waits until it is answered or stopped.
    <section
      className="dock dock-question-waiting"
      data-testid="question-waiting"
      role="group"
      aria-label={t("question.label")}
    >
      <div className="dock-head">
        <span className="dock-label">{t("question.label")}</span>
        <span>{t("question.closedWaiting")}</span>
      </div>
      <div className="dock-body">
        <p className="dock-prompt">{pendingQuestion.prompt}</p>
        <div className="dock-actions">
          <button type="button" className="dock-allow" onClick={() => setClosedQuestionId(null)}>
            {t("question.reopen")}
          </button>
          <button type="button" className="dock-stop" onClick={() => void stop()}>
            {t("dialog.stopRun")}
          </button>
        </div>
      </div>
    </section>
  ) : pendingQuestion ? (
    <QuestionDock
      prompt={pendingQuestion.prompt}
      options={pendingQuestion.options}
      // The question event does not say whether several may be chosen, and the answer the
      // runtime waits for is one of the options (a plan is approve or reject): draw one choice.
      multiple={false}
      onAnswer={(answers) => void answer(pendingQuestion.requestId, answers, pendingQuestion.callId)}
      onClose={() => setClosedQuestionId(pendingQuestion.requestId)}
      onStopRun={() => void stop()}
    />
  ) : null;
  const isActive = (session: SessionSummary) => session.session_id === activeId;
  const activeSession = listed.find(isActive) ?? sessions.find(isActive);
  const originId = activeSession?.forked_from_session_id;
  const origin = listed.find((session) => session.session_id === originId);
  const activeModel = sessionModel === undefined ? activeSession?.model ?? null : sessionModel;
  const activeModelName = modelCatalog.find((model) => model.id === activeModel)?.label || activeModel;
  // The web knows the model and the cost of this conversation; the rest of the section is the
  // lists the person opens (skills, tools, MCP servers, memory).
  const footItems = inspectionFootItems({
    t,
    model: activeModelName,
    cost: sessionCost && !sessionCostFailed && sessionCost.usd_spent !== null ? { status: "priced", usd: sessionCost.usd_spent } : null,
    costSinceReopened: sinceReopened,
  }).filter((item) => item.id === "model" || item.id === "cost");
  const costItem = footItems.find((item) => item.id === "cost");
  const footCost = costItem?.value && sinceReopened ? `${costItem.label} ${costItem.value}` : costItem?.value ?? null;
  const attachmentUploading = attachments.some((item) => item.status === "uploading");
  const suggestionInput = useMemo(() => {
    const terminated = [...state.entries]
      .reverse()
      .find((entry) => entry.kind === "terminated");
    return {
      locale,
      sessionKey: activeId,
      permissionMode: permissionModeDraft,
      composerAvailable: !busy && !showSettings,
      empty: state.entries.length === 0,
      settled: state.status === "terminated",
      terminalReason:
        terminated?.kind === "terminated" ? terminated.reason : null,
      contextLabel: activeSession?.context_name ?? null,
      attachments: attachments.map(({ name, status }) => ({ name, status })),
      tools: state.entries.flatMap((entry) =>
        entry.kind === "tool"
          ? [
              {
                outcome: entry.outcome,
                artifactReference: entry.artifactReference,
              },
            ]
          : [],
      ),
    };
  }, [
    activeId,
    activeSession?.context_name,
    attachments,
    busy,
    locale,
    permissionModeDraft,
    showSettings,
    state.entries,
    state.status,
  ]);
  const suggestionsStaleKey = followUpSuggestionStaleKey(suggestionInput);
  useEffect(() => {
    setDismissedSuggestions([]);
  }, [suggestionsStaleKey]);
  const followUpSuggestions = deriveFollowUpSuggestions(suggestionInput)
    .filter((suggestion) => !dismissedSuggestions.includes(suggestion.id))
    .map((suggestion) => ({ ...suggestion, text: t(suggestion.textKey) }));

  const lostConnection = state.status === "error" || openingFailed;
  // This conversation cannot be opened again: it takes no message, so the composer waits until a
  // new chat or another conversation is opened.
  const conversationEnded = notice === "ended";
  // An earlier conversation, or one whose words are not there to read yet, is not drawn as followed.
  const live = stage === "live";
  const entries = opening
    ? userPrompt(state, opening.message.prompt, opening.at, opening.message.files, "opening").entries
    : state.entries;
  const noWords = transcriptNote !== null && entries.length === 0 ? transcriptNote : null;
  const writable = live || (stage === "earlier" && (transcriptNote === null || transcriptNote === "empty"));
  const startNewChat = () => {
    newChat();
    focusComposer();
  };

  return (
    <AppShell
      rail={
        <IconRail
          onNewConversation={() => {
            conversationPanel.dismissIfOverlay();
            newChat();
            setShowSettings(false);
          }}
          newConversationCurrent={!showSettings && activeId === null}
          onToggleConversations={() => {
            // Settings has no conversation panel; the list button leaves it for the list.
            if (showSettings) {
              setShowSettings(false);
              conversationPanel.setOpen(true);
            } else {
              conversationPanel.toggle();
            }
          }}
          conversationsOpen={conversationPanel.open && !showSettings}
          onOpenSettings={() => {
            const next = !showSettings;
            setShowSettings(next);
            if (next) {
              forkingNow.current = null;
              conversationPanel.dismissIfOverlay();
              void refreshAgentControls();
              refreshCosts();
            }
          }}
          settingsOpen={showSettings}
          settingsButtonRef={settingsButtonRef}
          onLogout={onLogout}
        >
          <LanguageSwitcher />
          <ThemeToggle />
        </IconRail>
      }
      sidebarOpen={conversationPanel.open}
      sidebarOverlay={conversationPanel.overlay}
      onDismissSidebar={() => conversationPanel.setOpen(false)}
      sidebar={
        <Sidebar
          sessions={sessions}
          activeId={activeId}
          stateOf={(session): RunState | undefined => {
            if (live && session.session_id === activeId && runState !== "idle") return runState;
            return notes[session.session_id]?.state;
          }}
          onOpen={(id) => {
            conversationPanel.dismissIfOverlay();
            setShowSettings(false);
            void selectSession(id);
          }}
          onNew={() => {
            conversationPanel.dismissIfOverlay();
            setShowSettings(false);
            newChat();
          }}
          onRename={(id, title) => void renameSession(id, title)}
          onDelete={(id) => void deleteSession(id)}
          onToggleStar={(id, next) => void toggleStar(id, next)}
          onSearch={(query) => void searchSessions(query)}
          onBulkDelete={(ids) => void bulkDeleteSessions(ids)}
          loading={loadingSessions}
        />
      }
      header={
        <ChatHeader
          status={live ? state.status : null}
          usage={state.usage}
          cost={sessionCostFailed ? null : sessionCost?.usd_spent ?? null}
          sinceReopened={sinceReopened}
          inspectOpen={showInspect}
          onToggleInspect={() => setShowInspect((value) => !value)}
          inspectButtonRef={inspectButtonRef}
          contextName={activeSession?.context_name ?? undefined}
          title={activeSession?.label ?? undefined}
          branchOf={
            originId
              ? { name: origin ? titleOf(origin) : null, onOpen: () => void selectSession(originId, { focus: true }) }
              : undefined
          }
        />
      }
      banner={
        lostConnection || notice || forkNotice ? (
          <>
            {lostConnection ? (
              <ErrorBanner onRetry={retry} />
            ) : notice ? (
              <SessionNotice
                kind={notice}
                onAction={
                  notice === "conflict"
                    ? () => void endBusySessionAndSend()
                    : notice === "ended"
                      ? startNewChat
                      : undefined
                }
              />
            ) : null}
            {forkNotice === "disconnected" ? (
              lostConnection ? null : <ErrorBanner />
            ) : forkNotice && forkNotice !== notice ? (
              <SessionNotice kind={forkNotice} />
            ) : null}
          </>
        ) : undefined
      }
      panel={
        <ActivityColumn
          chat={state}
          past={live ? undefined : stage === "loading" || noWords === "failed" || noWords === "not-stored" ? "unread" : "read"}
          model={activeModelName}
          onAttachReference={live ? attachArtifactReference : undefined}
          onRetry={regenerate}
          canRetry={!busy}
          onFollowUp={focusComposer}
          top={waitingBlock}
        >
          <InspectionFoot
            model={activeModelName}
            cost={footCost}
            items={footItems}
            open={showInspect}
            onOpenChange={setShowInspect}
          >
            {showInspect ? <InspectionPanel host={host} /> : null}
          </InspectionFoot>
        </ActivityColumn>
      }
      attention={waitingBlock !== null}
      waiting={waitingBlock}
      composerHidden={showSettings}
      bare={showSettings}
      // Only a new conversation is the centred start: one that has ended, or has no words to show, is not.
      chatStage={!showSettings && live && !noWords && !closed && entries.length === 0 ? "empty" : "thread"}
      composer={!writable ? (
        stage === "earlier" && transcriptNote === "not-stored" ? (
          <div className="composer-area">
            <ReadOnlyStrip onNewChat={startNewChat} />
          </div>
        ) : null
      ) : (
        <>
          <FollowUpSuggestions
            suggestions={followUpSuggestions}
            disabled={conversationEnded}
            onSelect={(suggestion) => {
              setComposerDraft(suggestion.text);
              setDismissedSuggestions((current) => [...current, suggestion.id]);
              focusComposer();
            }}
            onDismiss={(id) =>
              setDismissedSuggestions((current) => [...current, id])
            }
          />
          <Composer
            disabled={busy || conversationEnded}
            running={state.status === "running" || opening !== null}
            onStop={() => void stop()}
            unavailable={conversationEnded}
            sendDisabled={attachmentUploading}
            onSend={(text) => void send(text)}
            value={composerDraft}
            onValueChange={setComposerDraft}
            focusToken={composerFocusToken}
            hidden={showSettings}
            placeholder={!conversationEnded && (closed || sinceReopened) ? t("composer.goOn") : undefined}
            note={closed && !conversationEnded && !busy ? t("composer.goOnNote") : undefined}
            commands={[{ id: "toggle-inspect", label: t("composer.toggleInspect") }]}
            onCommand={(id) => {
              if (id === "toggle-inspect") setShowInspect((value) => !value);
            }}
            loadMentions={loadMentions}
            extras={
              <>
                {activeModel ? (
                  <span className="active-model">{t("composer.activeModel")}: {activeModelName}</span>
                ) : null}
                <ModelSelector
                  client={host.webClient}
                  value={selectedModel}
                  onChange={changeModel}
                  scope={activeId ? "next" : "current"}
                  onCatalog={setModelCatalog}
                />
                <Attachments
                  client={host.webClient}
                  value={attachments}
                  onChange={setAttachments}
                  disabled={conversationEnded}
                />
              </>
            }
          />
        </>
      )}
    >
      <div className="conversation-view" hidden={showSettings}>
        {noWords ? (
          <TranscriptNote
            kind={noWords}
            onRetry={noWords === "failed" && activeId ? () => void readConversation(activeId) : undefined}
          />
        ) : (
          <MessageList
            key={transcriptKey}
            entries={entries}
            // Nothing more comes into a closed conversation: all of its last reply is drawn.
            streaming={runState === "streaming" && !closed}
            waitingCall={state.pendingApproval?.callId}
            waitingFor={(pendingApproval ?? pendingQuestion)?.requestId}
            onRegenerate={live ? regenerate : undefined}
            canRegenerate={!busy}
            onRetryFailed={writable && !busy && !conversationEnded ? regenerate : undefined}
            onFork={(index) => void forkFrom(index)}
            newFrom={newFromHere(activeSession, state.entries)}
            loading={stage === "loading"}
            ended={closed}
          />
        )}
      </div>
      {showSettings ? (
        <CapabilitySettingsView
          host={host}
          sessionId={sessionId.current}
          sessionOwned={Boolean(
            activeSession && activeSession.session_id === sessionId.current,
          )}
          sessionContext={
            activeSession?.session_id === sessionId.current ? activeSession : null
          }
          agentControls={agentControls}
          agentControlsLoading={agentControlsLoading}
          agentControlsFailed={agentControlsFailed}
          permissionModeDraft={permissionModeDraft}
          onPermissionModeChange={setPermissionModeDraft}
          onAgentControlsRefresh={() => {
            void refreshAgentControls();
            refreshCosts();
          }}
          sessionCost={sessionCost}
          costSinceReopened={sinceReopened}
          monthlyCost={monthlyCost}
          sessionCostLoading={sessionCostLoading}
          monthlyCostLoading={monthlyCostLoading}
          sessionCostFailed={sessionCostFailed}
          monthlyCostFailed={monthlyCostFailed}
          onContextBound={refreshSessions}
          onBack={() => {
            setShowSettings(false);
            settingsButtonRef.current?.focus();
          }}
        />
      ) : null}
    </AppShell>
  );
}
