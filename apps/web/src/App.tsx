import {
  ActivityColumn,
  ApprovalDock,
  InspectionFoot,
  inspectionFootItems,
  IconRail,
  QuestionDock,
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
  RawEvent,
  SessionCostView,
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
  type WebPresentationHost,
  type WebPresentationHostOptions,
} from "./presentation-host";
import {
  approvalDecided,
  errored,
  initialState,
  questionAnswered,
  reduce,
  runSettled,
  streamOpened,
  userPrompt,
  type ChatState,
} from "./state/chat";
import { runOutcome } from "./lib/runOutcome";
import {
  byRecentActivity,
  chooseActiveAfterDelete,
  loadPreferredModel,
  savePreferredModel,
  titleFromPrompt,
} from "./state/sessions";

// The live session this tab opened, written only while the page unloads (pagehide) and
// released by the next page load in the same tab. A duplicated tab copies sessionStorage
// while the original page is still alive, so it never finds — and never ends — that run.
const LIVE_SESSION_KEY = "loopplane.liveSession";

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
  const [activeId, setActiveId] = useState<string | null>(null);
  const [showInspect, setShowInspect] = useState(false);
  // The question the person closed with Escape without answering it (the run is still waiting).
  const [closedQuestionId, setClosedQuestionId] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const conversationPanel = useConversationPanel();
  const conversationNotes = useConversationNotes();
  const { notes } = conversationNotes;
  const [selectedModel, setSelectedModel] = useState<string | null>(() =>
    loadPreferredModel(),
  );
  const [sessionModel, setSessionModel] = useState<string | null>(null);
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
  const [composerFocusToken, setComposerFocusToken] = useState(0);
  const [dismissedSuggestions, setDismissedSuggestions] = useState<string[]>([]);
  const [agentControls, setAgentControls] =
    useState<AgentControlProjection | null>(null);
  const [agentControlsLoading, setAgentControlsLoading] = useState(false);
  const [agentControlsFailed, setAgentControlsFailed] = useState(false);
  const [permissionModeDraft, setPermissionModeDraft] = useState<string | null>(
    null,
  );
  const [sessionCost, setSessionCost] = useState<SessionCostView | null>(null);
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
  const [loadingHistory, setLoadingHistory] = useState(false);

  // `draft` is what the composer holds now; a send that failed passes its own message and files.
  function fail(error: unknown, draft = latestDraft.current, sent: Attachment[] = []) {
    // Web-only auth status remains classified by the host; the UI owns only its safe outcome.
    if (host.isUnauthorized(error)) leaveForLogin(draft, sent);
    else setState(errored);
  }

  // The composer goes away with this view. An upload that is still running cannot end in the
  // next one, so only the finished ones are kept.
  function leaveForLogin(draft: string, sent: Attachment[] = []) {
    const files = withReturned(sent, latestAttachments.current);
    onUnauthorized?.(draft, files.filter((item) => item.status === "done"));
  }

  function readEvents(id: string) {
    if (reading.current) return;
    reading.current = true;
    streamClosed.current = null;
    setState(streamOpened);
    streamUnsubscribe.current = host.subscribeProgress(
      id,
      (event) => setState((current) => reduce(current, event)),
      (error) => {
        reading.current = false;
        streamUnsubscribe.current = null;
        if (host.isNotFound(error)) markEnded(id);
        else fail(error);
      },
      () => {
        reading.current = false;
        streamUnsubscribe.current = null;
        streamClosed.current = id;
      },
    );
  }

  // The conversation is not live on the server any more: say so, never "Disconnected".
  function markEnded(id: string) {
    if (ownedSession.current === id) ownedSession.current = null;
    setNotice("ended");
  }

  // End a session this tab opened without deleting it: its history stays readable. The next
  // open waits for the release so it does not race the slot the release is freeing.
  function release(id = ownedSession.current) {
    if (!id) return;
    if (ownedSession.current === id) ownedSession.current = null;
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
    setSessionModel(model);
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

  // Take back an optimistic user line whose message never reached the server.
  function withdrawPrompt(prompt: string, previous: ChatState["status"]) {
    setState((current) => {
      const last = current.entries[current.entries.length - 1];
      const entries =
        last?.kind === "user" && last.text === prompt
          ? current.entries.slice(0, -1)
          : current.entries;
      const status = previous === "error" || previous === "running" ? "idle" : previous;
      return { ...current, entries, status };
    });
    setComposerDraft(prompt);
  }

  // Goes with giving the text back: the files return to the composer, once, ahead of any added
  // since, and the line that stays in the transcript names none.
  function returnFiles(sent: Attachment[], names: string[] | undefined) {
    if (!names) return;
    setAttachments((current) => withReturned(sent, current));
    setState((current) => ({
      ...current,
      entries: current.entries.map((entry) =>
        entry.kind === "user" && entry.files === names ? { kind: "user", text: entry.text } : entry,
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

  async function refreshSessionCost(id = sessionId.current) {
    if (!id) {
      setSessionCost(null);
      setSessionCostFailed(false);
      return;
    }
    setSessionCostLoading(true);
    try {
      const cost = await host.getSessionCost(id);
      if (sessionId.current === id) {
        setSessionCost(cost);
        setSessionCostFailed(false);
      }
    } catch {
      if (sessionId.current === id) {
        setSessionCost(null);
        setSessionCostFailed(true);
      }
    } finally {
      if (sessionId.current === id) setSessionCostLoading(false);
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
    if (!prompt.trim()) return;
    const previousStatus = state.status;
    setNotice(null);
    const completedAttachments = attachments.filter(
      (item) => item.status === "done" && item.reference,
    );
    const uploads = completedAttachments.map((item) => ({
      reference: item.reference as string,
    }));
    // The message names what goes with it.
    const files = completedAttachments.length > 0 ? completedAttachments.map((item) => item.name) : undefined;
    const includesNonImage = completedAttachments.some(
      (item) => !item.mediaType?.startsWith("image/"),
    );

    // The files leave the composer as the message that shows them appears. What is still there
    // (a failed upload, anything attached from now on) is not part of it.
    setState((current) => userPrompt(current, prompt, undefined, files));
    setAttachments((current) => current.filter((item) => !completedAttachments.includes(item)));
    let id: string;
    try {
      const ensured = await ensureSession();
      id = ensured.id;
      if (ensured.opened) void nameSession(id, prompt);
    } catch (error) {
      // The message never reached the server: keep it once, in the composer.
      returnFiles(completedAttachments, files);
      if (host.isConflict(error)) {
        withdrawPrompt(prompt, previousStatus);
        pendingPrompt.current = prompt;
        setNotice(afterConflict ? "busy" : "conflict");
      } else {
        setComposerDraft(prompt);
        fail(error, prompt, completedAttachments);
      }
      return;
    }
    try {
      if (includesNonImage) {
        const projection = await host.getAgentControls(id);
        if (sessionId.current === id) {
          setAgentControls(projection);
          setAgentControlsFailed(false);
        }
        if (!projection.actions.includes("attach_non_image_upload")) {
          throw new Error("upload reference unavailable");
        }
      }

      // The run is about to start: read the conversation's cost now so the inspection foot
      // does not wait for the submit to resolve (the refresh after it stays).
      void refreshSessionCost(id);
      const submitted = ++submitCount.current;
      const result =
        permissionModeDraft || uploads.length > 0
          ? await host.submit(id, prompt, {
              ...(permissionModeDraft
                ? { permissionMode: permissionModeDraft }
                : {}),
              ...(uploads.length > 0 ? { uploads } : {}),
            })
          : await host.submit(id, prompt);
      if (submitted === submitCount.current) settleFromOutcome(id, result);
      setPermissionModeDraft(null);
      void refreshAgentControls(id);
      refreshCosts(id);
      void refreshSessions();
    } catch (error) {
      returnFiles(completedAttachments, files);
      if (host.isNotFound(error)) {
        // Submitting into a conversation that is not live: the message was not accepted.
        withdrawPrompt(prompt, previousStatus);
        markEnded(id);
        return;
      }
      setComposerDraft(prompt);
      fail(error, prompt, completedAttachments);
    }
  }

  // 409 action: end the user's other live session, then send the pending message once. The
  // slot is host-wide, so when nothing of the user's can be ended, or the open still answers
  // 409, say the server is busy instead of trying again.
  async function endBusySessionAndSend() {
    const text = composerDraft.trim() || pendingPrompt.current;
    if (!text) return;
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
      try {
        await host.cancel(candidate);
        ended = true;
        break;
      } catch (error) {
        if (host.isUnauthorized(error)) {
          setComposerDraft(text);
          leaveForLogin(text);
          return;
        }
        // 404: that conversation was not live; try the next one.
      }
    }
    if (!ended) {
      setComposerDraft(text);
      setNotice("busy");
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
    setComposerFocusToken((current) => current + 1);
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
    if (sessionId.current) {
      await host.answerApproval(sessionId.current, requestId, decision);
    }
    // Also keeps a denial on the tool row: the runtime reports it as a plain failure.
    setState((current) => approvalDecided(current, decision, callId));
  }

  async function answer(requestId: string, answers: string[], callId?: string) {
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
    setState((current) => runSettled(current, { ...outcome, source: "outcome" }));
    if (outcome.reason === "cancelled" && streamClosed.current === id) markEnded(id);
  }

  async function stop() {
    const id = sessionId.current;
    if (!id) return;
    try {
      await host.cancel(id);
    } catch (error) {
      fail(error);
      return;
    }
    // Cancel also closes the session on the server; there is nothing left to release.
    if (ownedSession.current === id) ownedSession.current = null;
    if (sessionId.current !== id) return;
    // The server confirmed it: the run is stopped and the session closed. Its stream ends
    // without a terminal event, so the confirmation ends the run.
    setState((current) =>
      runSettled(current, { reason: "cancelled", source: "stop", byUser: true }),
    );
    markEnded(id);
  }

  function changeModel(model: string | null) {
    setSelectedModel(model);
    savePreferredModel(model);
  }

  async function refreshSessions() {
    try {
      setSessions(await host.listSessions());
    } catch {
      setSessions([]);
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
      setSessions(trimmed ? await host.searchSessions(trimmed) : await host.listSessions());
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

  async function forkFrom(sequence: number) {
    if (!sessionId.current) return;
    try {
      const forked = await host.forkSession(sessionId.current, { sequence });
      void refreshSessions();
      void selectSession(forked.session_id);
    } catch (error) {
      fail(error);
    }
  }

  // 032 — retry: clear the error and re-establish the live stream.
  function retry() {
    setState((current) => ({ ...current, status: "idle" }));
    if (sessionId.current) void readEvents(sessionId.current);
  }

  // Starting a new chat ends the previous session (owner decision, F1); the composer draft stays.
  function newChat() {
    streamUnsubscribe.current?.();
    streamUnsubscribe.current = null;
    release();
    setNotice(null);
    sessionId.current = null;
    reading.current = false;
    setActiveId(null);
    setSessionModel(null);
    setAgentControls(null);
    setAgentControlsFailed(false);
    setPermissionModeDraft(null);
    setSessionCost(null);
    setMonthlyCost(null);
    setSessionCostFailed(false);
    setMonthlyCostFailed(false);
    setState(initialState);
  }

  async function selectSession(id: string) {
    if (id === activeId) return;
    streamUnsubscribe.current?.();
    streamUnsubscribe.current = null;
    if (ownedSession.current !== id) release();
    setNotice(null);
    sessionId.current = id;
    setAgentControls(null);
    setAgentControlsFailed(false);
    setPermissionModeDraft(null);
    setSessionCost(null);
    setSessionCostFailed(false);
    setSessionModel(sessions.find((session) => session.session_id === id)?.model ?? null);
    reading.current = false;
    setActiveId(id);
    // Replay history through the same reducer, then stream live (R6).
    let next = initialState;
    setLoadingHistory(true);
    try {
      const events = (await host.history(id)) as RawEvent[];
      for (const event of events) next = reduce(next, event);
    } catch {
      next = initialState;
    } finally {
      setLoadingHistory(false);
    }
    setState(next);
    void refreshAgentControls(id);
    refreshCosts(id);
    void readEvents(id);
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
      if (ownedSession.current) sessionStorage.setItem(LIVE_SESSION_KEY, ownedSession.current);
    };
    // Restored from the back/forward cache: this page still holds its session.
    const onPageShow = (event: Event) => {
      if ((event as PageTransitionEvent).persisted) sessionStorage.removeItem(LIVE_SESSION_KEY);
    };
    window.addEventListener("pagehide", onPageHide);
    window.addEventListener("pageshow", onPageShow);
    return () => {
      window.removeEventListener("pagehide", onPageHide);
      window.removeEventListener("pageshow", onPageShow);
      release();
    };
  }, [host]);

  // What this device last saw of how a conversation's run ended: the list shows it for the
  // conversations that are not open, where no run is being watched.
  const runState = chatRunState(state);
  useRunNotes(conversationNotes, activeId, runState, { enabled: !loadingHistory });

  const pendingApproval = state.pendingApproval;
  const pendingQuestion = state.pendingQuestion;
  // What waits for the person sits at the top of the activity column; while settings is open
  // and the column is not drawn, the shell shows it above the settings screen instead.
  const waitingBlock = pendingApproval ? (
    <ApprovalDock
      toolName={pendingApproval.toolName}
      input={pendingApproval.inputSummary}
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
  const activeSession = sessions.find((session) => session.session_id === activeId);
  const activeModel = sessionModel ?? activeSession?.model ?? null;
  const activeModelName = modelCatalog.find((model) => model.id === activeModel)?.label || activeModel;
  // The web knows the model and the cost of this conversation; the rest of the section is the
  // lists the person opens (skills, tools, MCP servers, memory).
  const footItems = inspectionFootItems({
    t,
    model: activeModelName,
    cost: sessionCost && !sessionCostFailed && sessionCost.usd_spent !== null ? { status: "priced", usd: sessionCost.usd_spent } : null,
  }).filter((item) => item.id === "model" || item.id === "cost");
  const footCost = footItems.find((item) => item.id === "cost")?.value ?? null;
  const attachmentUploading = attachments.some((item) => item.status === "uploading");
  const suggestionInput = useMemo(() => {
    const terminated = [...state.entries]
      .reverse()
      .find((entry) => entry.kind === "terminated");
    return {
      locale,
      sessionKey: activeId,
      permissionMode: permissionModeDraft,
      composerAvailable: state.status !== "running" && !showSettings,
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

  // The server closed this conversation (Stop, or it was no longer live): it takes no new
  // message, so the composer waits until a new chat or another conversation is opened.
  const conversationEnded = notice === "ended";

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
            if (session.session_id === activeId && runState !== "idle") return runState;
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
          status={state.status}
          usage={state.usage}
          cost={sessionCostFailed ? null : sessionCost?.usd_spent ?? null}
          inspectOpen={showInspect}
          onToggleInspect={() => setShowInspect((value) => !value)}
          inspectButtonRef={inspectButtonRef}
          contextName={activeSession?.context_name ?? undefined}
          title={activeSession?.label ?? undefined}
        />
      }
      banner={
        state.status === "error" ? (
          <ErrorBanner onRetry={retry} />
        ) : notice ? (
          <SessionNotice
            kind={notice}
            onAction={
              notice === "conflict"
                ? () => void endBusySessionAndSend()
                : notice === "ended"
                  ? () => {
                      newChat();
                      setComposerFocusToken((current) => current + 1);
                    }
                  : undefined
            }
          />
        ) : undefined
      }
      panel={
        <ActivityColumn
          chat={state}
          model={activeModelName}
          onAttachReference={attachArtifactReference}
          onRetry={regenerate}
          onFollowUp={() => setComposerFocusToken((current) => current + 1)}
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
      // An ended conversation is never the centred start: its notice stays under the header.
      chatStage={!showSettings && !conversationEnded && state.entries.length === 0 ? "empty" : "thread"}
      composer={
        <>
          <FollowUpSuggestions
            suggestions={followUpSuggestions}
            disabled={conversationEnded}
            onSelect={(suggestion) => {
              setComposerDraft(suggestion.text);
              setDismissedSuggestions((current) => [...current, suggestion.id]);
              setComposerFocusToken((current) => current + 1);
            }}
            onDismiss={(id) =>
              setDismissedSuggestions((current) => [...current, id])
            }
          />
          <Composer
            disabled={state.status === "running" || conversationEnded}
            running={state.status === "running"}
            onStop={() => void stop()}
            unavailable={conversationEnded}
            sendDisabled={attachmentUploading}
            onSend={(text) => void send(text)}
            value={composerDraft}
            onValueChange={setComposerDraft}
            focusToken={composerFocusToken}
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
      }
    >
      <div className="conversation-view" hidden={showSettings}>
        <MessageList
          entries={state.entries}
          // Nothing more comes into an ended conversation: all of its last reply is drawn.
          streaming={runState === "streaming" && !conversationEnded}
          waitingCall={state.pendingApproval?.callId}
          onRegenerate={regenerate}
          canRegenerate={state.status !== "running"}
          onFork={(sequence) => void forkFrom(sequence)}
          loading={loadingHistory}
          ended={conversationEnded}
        />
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
