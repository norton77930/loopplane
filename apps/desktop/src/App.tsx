/**
 * Desktop composition: multi-pane shell + single active lease (T031/T045/T053).
 */


import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  assignPaneSession,
  claimLease,
  closePane,
  CoworkShell,
  CapabilitySettingsView,
  AgentControlsSettings,
  McpSettings,
  MemorySettings,
  ModelDefaultSettings,
  ScheduleSettings,
  SkillSettings,
  WorkspaceSettings,
  createEmptyWorkspace,
  focusPane,
  getFocusedPane,
  growTextarea,
  IconRail,
  ActivityColumn,
  ApprovalDock,
  QuestionDock,
  InspectionFoot,
  inspectionFootItems,
  resetTextareaHeight,
  runStateKey,
  RuntimeUnavailable,
  openPane,
  permissionPostureLabel,
  statusLabel,
  releaseLease,
  setPaneDraft,
  shouldSubmitOnKey,
  chatRunState,
  endedStateOf,
  endingOf,
  fileChangeGrantChanged,
  pastEndingOf,
  useConversationNotes,
  useConversationPanel,
  useRunNotes,
  type RecordedMessage,
  type AuditEntry,
  type ChatState,
  type PaneWorkspaceState,
  type RunState,
  type PresentationAgentControls,
  type PresentationCapability,
  type PresentationInspection,
} from "@loopplane/cowork-presentation";
import { FileChangeGrantLine } from "./FileChangeGrantLine";
import { createDesktopPresentationHost } from "./presentation-host";
import {
  createMcpSettingsService,
  createMemorySettingsService,
  createModelDefaultSettingsService,
  createScheduleSettingsService,
  createSkillSettingsService,
  createWorkspaceSettingsService,
} from "./services/capability-services";
import { MessageList } from "@web/components/MessageList";
import {
  approvalDecided,
  errored,
  initialState,
  lastRunOver,
  recordedPosition,
  reduce,
  runSettled,
  shownPosition,
  streamOpened,
  userPrompt,
} from "@web/state/chat";
import type { RawEvent } from "@web/api/types";
import type { ConversationEntry } from "@web/state/chat";
import { titleFromPrompt } from "@web/state/sessions";

import { FILE_CHANGE_TOOLS } from "../electron/file-change-tools";
import { isRuntimeFailureReason } from "../electron/runtime-wording";
import { presentActivityChat } from "./activityPresentation";
import { useTranslation } from "./i18n";
import { sessionDisplayTitle } from "./sessionTitle";
import { createToolRowDescriber } from "./toolOutcome";
import { GENERIC_WORKSPACE_LABEL, WorkspaceName, workspaceDisplayName } from "./workspaceName";
import { useWorkspaceProbe } from "./useWorkspaceProbe";
import { BackupRestoreView } from "./components/BackupRestoreView";
import {
  ProviderSettings,
  type ProviderSettingsPort,
} from "./components/ProviderSettings";
import { RailPrefs } from "./components/RailPrefs";
import { SessionSidebar, type ListState } from "./components/SessionSidebar";
import type { ProviderView, StoppedByReload } from "./global";
import { StoppedByReloadNote } from "./StoppedByReloadNote";
import type {
  SessionSummaryView,
  SidecarTransport,
  WorkspacePresence,
  WorkspaceView,
} from "./sidecar";

/**
 * 083 Wave 6 (ADR 0017): the composer's slash-command hint. Must stay in sync
 * with `default_registry()` in `src/loopplane/commands` — the registry is the
 * authority; this list only renders the hint.
 */
const COMMAND_NAMES = ["/cost", "/model", "/memory", "/compact"] as const;

/**
 * 083 Wave 1: session + month-to-date spend, projected by the sidecar with the
 * distinction carried in the data (`status`), never reconstructed here. `usd`
 * is the host's exact Decimal string — rendered verbatim, never reformatted.
 */
export type CostPart = {
  status:
    | "priced"
    | "partially_unpriced"
    | "unpriced"
    | "unknown"
    | "unavailable"
    | "available";
  usd: string | null;
};

const COST_STATUSES = new Set([
  "priced",
  "partially_unpriced",
  "unpriced",
  "unknown",
  "unavailable",
  "available",
]);

export function narrowCostPart(value: unknown): CostPart | null {
  if (!value || typeof value !== "object") return null;
  const status = (value as { status?: unknown }).status;
  const usd = (value as { usd?: unknown }).usd;
  if (typeof status !== "string" || !COST_STATUSES.has(status)) return null;
  return {
    status: status as CostPart["status"],
    usd: typeof usd === "string" ? usd : null,
  };
}

/** Absence is its own state — an unpriced or unknown figure never renders as $0. */
export function sessionCostStripText(
  part: CostPart,
  t: (key: string) => string,
): string {
  if (part.usd !== null && part.status === "priced") return `$${part.usd}`;
  if (part.usd !== null && part.status === "partially_unpriced")
    return `$${part.usd} (${t("cost.partial")})`;
  if (part.status === "unpriced") return t("cost.unpriced");
  if (part.status === "unknown") return t("cost.unknown");
  return t("cost.unavailable");
}

export function monthlyCostLineText(
  part: CostPart | null,
  t: (key: string) => string,
): string | null {
  if (!part) return null;
  if (part.status === "available" && part.usd !== null)
    return `${t("cost.monthly")}: $${part.usd}`;
  return t("cost.monthlyUnavailable");
}

/** The requests for one list, numbered so an older answer never replaces a newer one. */
type ListReads = { sent: number; answered: number; failed: number };

const noReads = (): ListReads => ({ sent: 0, answered: 0, failed: 0 });

/**
 * Ask for a list and report the answer (#107). A failure counts only for the newest
 * request, and only a request sent after it clears it.
 */
async function readList<T>(
  reads: ListReads,
  ask: () => Promise<T>,
  show: (rows: T) => void,
  setState: (state: ListState) => void,
  mounted: { current: boolean },
): Promise<void> {
  const request = ++reads.sent;
  try {
    const rows = await ask();
    if (!mounted.current || request <= reads.answered) return;
    reads.answered = request;
    show(rows);
    if (request > reads.failed) setState("read");
  } catch {
    if (!mounted.current || request !== reads.sent) return;
    reads.failed = request;
    setState("failed");
  }
}

/**
 * Run-end reasons the runtime's closed `TerminationReason` set can produce,
 * worded for the header. An unrecognised reason gets the word of its run state, as
 * in the activity column and the conversation list ("Failed", #86), and is never
 * shown raw: no internal value reaches the screen or a screen reader.
 */
const STOPPED_REASON_KEYS: Record<string, string> = {
  "unrecoverable-error": "status.stopped.unrecoverable-error",
  "turn-budget-exhausted": "status.stopped.turn-budget-exhausted",
  "budget-exceeded": "status.stopped.budget-exceeded",
  cancelled: "status.stopped.cancelled",
};

/**
 * The sidecar sends each capability's English label as data. The ids are a
 * fixed set, so the renderer words them in the active language; an id it does
 * not know keeps the label it arrived with.
 */
const CAPABILITY_LABEL_KEYS: Record<string, string> = {
  memory: "capability.memory",
  skills: "capability.skills",
  mcp: "capability.mcp",
  agent_controls: "capability.agent_controls",
  inspection: "capability.inspection",
  schedules: "capability.schedules",
  contexts: "capability.contexts",
  model_default: "capability.model_default",
  cost: "capability.cost",
};

/** The ending of the run just closed is the person's own: they pressed Stop. */
function markEndingByUser(chat: ChatState): ChatState {
  const at = chat.entries.map((entry) => entry.kind).lastIndexOf("terminated");
  const ending = chat.entries[at];
  if (ending?.kind !== "terminated") return chat;
  return { ...chat, entries: chat.entries.map((entry, index) => (index === at ? { ...ending, byUser: true as const } : entry)) };
}

export function stoppedText(
  reason: string,
  t: (key: string, values?: Record<string, string>) => string,
): string {
  const key = STOPPED_REASON_KEYS[reason];
  return key ? t(key) : t(runStateKey(endedStateOf(reason)));
}

/** The causes the header has its own words for. */
type WordedCause = "cut" | "blocked";

/**
 * A finished run's ending, worded: a clean finish says so, anything else names its cause.
 * A cut reply ends as a clean finish but never reads as one (ADR 0026), and a message a rule
 * blocked ends as cancelled although nobody cancelled it (#46): their cause words them.
 */
export function outcomeText(
  reason: string | null,
  t: (key: string, values?: Record<string, string>) => string,
  cause?: WordedCause,
): string {
  if (cause) return t(cause === "cut" ? "status.replyCut" : "status.messageBlocked");
  return !reason || reason === "natural-completion" || reason === "completed"
    ? t("status.finished")
    : stoppedText(reason, t);
}

/** Which ending the status chip shows. */
function outcomeEnding(reason: string | null, cause?: WordedCause): RunState {
  if (cause) return cause === "cut" ? "limited" : "failed";
  if (!reason || reason === "natural-completion" || reason === "completed") return "completed";
  return endedStateOf(reason);
}

const FILES_IN_USE_KEY = "desktop.error.files_in_use";

/** What to say about a failed delete; only the end of the bridge's message names the reason. */
function deleteProblemKey(error: unknown): string {
  return error instanceof Error && error.message.endsWith(FILES_IN_USE_KEY)
    ? FILES_IN_USE_KEY
    : "session.deleteFailed";
}

/** What the window says when a conversation could not be opened, read or forked. */
const CONVERSATION_PROBLEMS = {
  open: { testId: "conversation-open-failed", key: "session.openFailed" },
  read: { testId: "conversation-read-failed", key: "session.readFailed" },
  forkUnfinished: { testId: "conversation-fork-failed", key: "notice.forkUnfinished" },
  fork: { testId: "conversation-fork-failed", key: "notice.forkFailed" },
} as const;

/** Why no branch was made; as above, only the end of the message names the reason. */
function forkProblem(error: unknown): keyof typeof CONVERSATION_PROBLEMS {
  return error instanceof Error && error.message.endsWith("desktop.error.fork_refused")
    ? "forkUnfinished"
    : "fork";
}

/** `session.history` gives at most this much of a message. */
const HISTORY_TEXT_LIMIT = 4096;

/** The messages of `session.history` with their numbers, to find that of one sent here. */
function recordedInHistory(raw: unknown): RecordedMessage[] {
  const entries = (raw as { entries?: unknown } | null)?.entries;
  if (!Array.isArray(entries)) return [];
  return (entries as RecordedMessage[]).map(({ position, role, text }) => ({
    position,
    role,
    text,
    cut: Array.from(text).length >= HISTORY_TEXT_LIMIT,
  }));
}

/**
 * What was said in a past conversation, from `session.history` (#20): the person's and the
 * assistant's text. Entries with no text (a tool call, the results sent back) are left out.
 * `position` is the number to fork at. How the last run ended is said when it did not end
 * well; the earlier runs have no such line here. Nothing runs in a conversation that is read this way.
 */
function transcriptEntries(raw: unknown): ConversationEntry[] {
  const entries = (raw as { entries?: unknown } | null)?.entries;
  if (!Array.isArray(entries)) return [];
  const said = entries.flatMap((entry): ConversationEntry[] => {
    const { role, text, position } = (entry ?? {}) as { role?: unknown; text?: unknown; position?: unknown };
    if ((role !== "user" && role !== "assistant") || typeof text !== "string" || !text.trim()) {
      return [];
    }
    const message = { text, ...(typeof position === "number" ? { position } : {}) };
    return [role === "user" ? { kind: role, ...message, over: true } : { kind: role, ...message }];
  });
  const reason = (raw as { last_run_ended?: unknown }).last_run_ended;
  const ending = typeof reason === "string" ? pastEndingOf(reason) : undefined;
  if (!ending || said.length === 0) return said;
  return [...said, { kind: "past-ending", ending, replied: said[said.length - 1]?.kind === "assistant" }];
}

export type DesktopShellPhase =
  | "ready"
  | "unavailable"
  | "incompatible"
  | "starting"
  | "running"
  | "cancelling"
  | "outcome"
  | "error";

export type AppProps = {
  transport: SidecarTransport | null;
  initialPhase?: DesktopShellPhase;
  resumeSessionId?: string | null;
};

export function App({
  transport,
  initialPhase = "ready",
  resumeSessionId = null,
}: AppProps) {
  const [state, setState] = useState(initialState);
  const [input, setInput] = useState("");
  const [phase, setPhase] = useState<DesktopShellPhase>(
    transport ? initialPhase : "unavailable",
  );
  const [outcomeLabel, setOutcomeLabel] = useState<string | null>(null);
  // Why a request to take over a pane was refused; shown at the foot of the activity column.
  const [paneNotice, setPaneNotice] = useState<string | null>(null);
  const [sessions, setSessions] = useState<SessionSummaryView[]>([]);
  const [workspaces, setWorkspaces] = useState<WorkspaceView[]>([]);
  const [sessionsState, setSessionsState] = useState<ListState>("loading");
  const [workspacesState, setWorkspacesState] = useState<ListState>("loading");
  const listReads = useRef({ sessions: noReads(), workspaces: noReads() });
  const [activeSessionId, setActiveSessionId] = useState<string | null>(
    resumeSessionId,
  );
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string | null>(
    null,
  );
  /** Workspaces whose folder `workspace.revalidate` refused (095 T035). */
  const [unusableWorkspaceIds, setUnusableWorkspaceIds] = useState<
    ReadonlySet<string>
  >(() => new Set());
  /** Stored label of the folder just removed, for the notice above the composer (096). */
  const [removedFolderLabel, setRemovedFolderLabel] = useState<string | null>(null);
  const conversationPanel = useConversationPanel();
  const conversationNotes = useConversationNotes();
  // What the open conversation's run is doing; the list shows it beside the title, and the
  // device remembers how the run ended for the list to show once another one is open.
  const runState = chatRunState(state);
  useRunNotes(conversationNotes, activeSessionId, runState, {
    folder: workspaces.find((workspace) => workspace.id === selectedWorkspaceId)?.label ?? null,
  });
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  /** The conversation being deleted; the runtime may wait a few seconds for its files. */
  const [deletingId, setDeletingId] = useState<string | null>(null);
  /** Why the last delete failed; the confirm dialog says it in place of its question. */
  const [deleteProblem, setDeleteProblem] = useState<{ id: string; key: string } | null>(null);
  /** The open conversation by the time a delete is done. */
  const openSessionId = useRef(activeSessionId);
  openSessionId.current = activeSessionId;
  const [paneWorkspace, setPaneWorkspace] = useState<PaneWorkspaceState>(() =>
    createEmptyWorkspace(),
  );
  const [ownerClosePaneId, setOwnerClosePaneId] = useState<string | null>(null);
  const [inspection, setInspection] = useState<PresentationInspection | null>(null);
  const [agentControls, setAgentControls] = useState<PresentationAgentControls | null>(null);
  const [capabilities, setCapabilities] = useState<PresentationCapability[] | null>(null);
  /** The last request for the capabilities failed; with no list yet, that is not "loading" (#59). */
  const [capabilitiesFailed, setCapabilitiesFailed] = useState(false);
  /** How often the runtime has reported ready; none yet means there is nothing to ask. */
  const [runtimeReadies, setRuntimeReadies] = useState(0);
  /** Requests for the capabilities, counted: the last one sent, and the last whose answer still counts. */
  const capabilityRequests = useRef({ sent: 0, settled: 0 });
  const [sessionCost, setSessionCost] = useState<CostPart | null>(null);
  const [monthlyCost, setMonthlyCost] = useState<CostPart | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [settingsTabId, setSettingsTabId] = useState("capabilities");
  const [providerView, setProviderView] = useState<ProviderView | null>(null);
  const [providerLoaded, setProviderLoaded] = useState(false);
  /**
   * The running runtime keeps the provider it was started with, whatever is stored since (#96).
   * Null until main has answered a status; a later one that fails changes nothing.
   */
  const [startedWithProvider, setStartedWithProvider] = useState<boolean | null>(null);
  const [showBackupRestore, setShowBackupRestore] = useState(false);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditFailed, setAuditFailed] = useState(false);
  /**
   * Main's public diagnostic as sent, or the key of a sentence of the window's own. A
   * key is translated when drawn, so the banner follows the language chosen now,
   * not the one in use when the runtime stopped.
   */
  const [runtimeDiagnostic, setRuntimeDiagnostic] = useState<
    { text: string } | { key: string } | null
  >(null);
  /** What main says brings a failed runtime back; only `restart_runtime` offers the button (#58). */
  const [runtimeRecovery, setRuntimeRecovery] = useState<string | null>(null);
  const [restartingRuntime, setRestartingRuntime] = useState(false);
  /** Renderer-transient one-run draft; only Host acceptance clears it. */
  const [permissionModeDraft, setPermissionModeDraft] = useState<string | null>(null);
  /** The run that a reload stopped: its conversation says so until a message is sent there (#180). */
  const [stoppedByReload, setStoppedByReload] = useState<StoppedByReload | null>(null);
  const askedForStopped = useRef(false);
  /** The person has opened or started a conversation; none is opened for them after that. */
  const placeChosen = useRef(false);
  const { t, locale } = useTranslation();
  /** Tool calls that had no result when the person stopped the run (spec 096 FR-002). */
  const [cancelledCalls, setCancelledCalls] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const mounted = useRef(true);
  const promptRef = useRef<HTMLTextAreaElement>(null);
  const runActive = useRef(false);
  /** The person pressed Stop on the run now going; read when the run's "cancelled" ending arrives. */
  const stopPressed = useRef(false);
  /** The local runtime stopped and has not come back; nothing from the old one is shown (#58). */
  const runtimeDown = useRef(false);
  /** How often it has stopped: a run that started before the last time belongs to a lost runtime. */
  const runtimeLosses = useRef(0);
  /**
   * How often main has said how the runtime is. Main says so at every change, so a status reply
   * that was asked for before the last time is out of date (#96).
   */
  const runtimeWords = useRef(0);
  const newPaneSeq = useRef(0);
  /** Set when the folder in use is removed: no other folder is picked until the person selects or binds one (096 FR-011). */
  const keepNoFolder = useRef(false);
  /**
   * The last conversation switch (#20). Opening a past conversation opens it in the runtime
   * before its history is read, so switches run one after another.
   */
  const conversationSwitch = useRef<Promise<void>>(Promise.resolve());
  /**
   * Switches not finished yet (#20). Set before a switch starts, so a message typed while a
   * conversation opens is not sent, and no other conversation is opened, until it is open:
   * the composer and the list are off meanwhile.
   */
  const switchesPending = useRef(0);
  const [switching, setSwitching] = useState(false);
  /**
   * The Fork whose new conversation takes the window. None once the person left the conversation
   * or went on in it: what an earlier one brings then is only listed.
   */
  const forkingNow = useRef<object | null>(null);
  /** A conversation that could not be opened, read or forked; said above the composer (#20). */
  const [transcriptProblem, setTranscriptProblem] = useState<keyof typeof CONVERSATION_PROBLEMS | null>(null);
  const pendingApproval = state.pendingApproval;
  const pendingQuestion = state.pendingQuestion;
  /** How far taking the file-change grant back has got (ADR 0031 D6). */
  const [grantTakeBack, setGrantTakeBack] = useState<"idle" | "pending" | "failed">("idle");
  const fileChangesGranted = state.fileChangesGranted === true;
  // What the runtime said of the grant holds for one subscription: the next one brings its own
  // word, and none when the window lets the conversation go. It is forgotten when the runtime
  // stops, and never comes back from history.
  const setFileChangeGrant = useCallback((granted: boolean) => {
    setState((current) => fileChangeGrantChanged(current, granted));
  }, []);
  const forgetFileChangeGrant = useCallback(() => setFileChangeGrant(false), [setFileChangeGrant]);
  useEffect(() => transport?.onSubscriptionChange?.(setFileChangeGrant), [transport, setFileChangeGrant]);
  useEffect(() => {
    if (!fileChangesGranted) setGrantTakeBack("idle");
  }, [fileChangesGranted]);
  /**
   * The question the person closed with Escape (#21). The run still waits for its answer,
   * so it stays on screen as a line that opens it again; a new question shows as a dialog.
   */
  const [closedQuestionId, setClosedQuestionId] = useState<string | null>(null);
  /** Names given here that the list does not have yet: the runtime stores one after the run. */
  const [newNames, setNewNames] = useState<Readonly<Record<string, string>>>({});
  const focusedPane = getFocusedPane(paneWorkspace);
  // The presentation lease marks the pane driving a run. With no run active
  // nothing is being driven, so whichever pane the user acts in may take it.
  const freeIdleLease = (ws: PaneWorkspaceState) =>
    runActive.current ? ws : releaseLease(ws);
  const claimForPane = (ws: PaneWorkspaceState, paneId: string) =>
    claimLease(freeIdleLease(ws), paneId);
  const presentationHost = useRef(createDesktopPresentationHost());
  const nameOf = (session: SessionSummaryView | undefined, sessionId: string) =>
    session?.title ?? newNames[sessionId] ?? null;
  /** One name for a conversation in the list, its tab and the header (#62). */
  const titleOf = (sessionId: string): string =>
    sessionDisplayTitle(nameOf(sessions.find((session) => session.session_id === sessionId), sessionId), t);
  const paneTitleFor = titleOf;

  // Each list is shown as soon as it answers, and one that fails keeps what it showed.
  const refreshLists = useCallback(async () => {
    if (!transport) return;
    await Promise.all([
      readList(
        listReads.current.sessions,
        () => transport.listSessions(),
        setSessions,
        setSessionsState,
        mounted,
      ),
      readList(
        listReads.current.workspaces,
        () => transport.listWorkspaces(),
        (listed) => {
          setWorkspaces(listed);
          const available = listed.find((x) => x.availability === "available");
          if (available && !keepNoFolder.current) {
            setSelectedWorkspaceId((current) => current ?? available.id);
          }
        },
        setWorkspacesState,
        mounted,
      ),
    ]);
  }, [transport]);

  /** Nothing is going to answer a list that is still loading, so it says it was not read. */
  const giveUpLoadingLists = useCallback(() => {
    const failed = (current: ListState) => (current === "loading" ? "failed" : current);
    setSessionsState(failed);
    setWorkspacesState(failed);
  }, []);

  /**
   * Whether the bound folder can still be used, and remember the answer.
   * `workspace.list` does not look at the disk, and a failed tool step reads the
   * same for one missing file as for a missing folder, so the check asks
   * `workspace.revalidate`, which refuses a removed or unreadable folder.
   */
  const checkWorkspace = useCallback(
    async (workspaceId: string): Promise<boolean> => {
      let usable = true;
      try {
        await transport?.revalidateWorkspace?.(workspaceId);
      } catch {
        usable = false;
      }
      if (mounted.current) {
        setUnusableWorkspaceIds((current) => {
          if (current.has(workspaceId) !== usable) return current;
          const next = new Set(current);
          if (usable) next.delete(workspaceId);
          else next.add(workspaceId);
          return next;
        });
      }
      return usable;
    },
    [transport],
  );

  // The folders the window lists now; a probe reply naming another id is ignored.
  const workspacesRef = useRef(workspaces);
  workspacesRef.current = workspaces;
  const probe = useMemo(
    () =>
      typeof transport?.probeWorkspaces === "function"
        ? () => transport.probeWorkspaces()
        : undefined,
    [transport],
  );
  // Show a folder that left the disk without the person sending a message (096
  // FR-018). Absent from a reply means unchanged; `revalidate` stays for runs.
  const applyPresence = useCallback((entries: WorkspacePresence[]) => {
    const listed = new Set(workspacesRef.current.map((workspace) => workspace.id));
    setUnusableWorkspaceIds((current) => {
      let next: Set<string> | null = null;
      for (const entry of entries) {
        if (!entry || typeof entry.id !== "string" || !listed.has(entry.id)) continue;
        if (entry.present !== true && entry.present !== false) continue;
        const missing = (next ?? current).has(entry.id);
        if (entry.present === missing) {
          next ??= new Set(current);
          if (entry.present) next.delete(entry.id);
          else next.add(entry.id);
        }
      }
      return next ?? current;
    });
  }, []);
  useWorkspaceProbe({
    probe,
    enabled: workspaces.length > 0,
    onReply: applyPresence,
  });

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      void transport?.dispose?.();
    };
  }, [transport]);

  // Whether a model provider is set up, and whether the running runtime was started with one.
  // Main answers with a public view only; the stored key never reaches the renderer.
  const refreshProvider = useCallback(async (mainAnswers = true) => {
    const providers = window.loopplaneDesktop?.providers;
    if (!providers) {
      setProviderLoaded(true);
      return;
    }
    const [view, status] = await Promise.allSettled([providers.get(), transport?.status?.()]);
    if (!mounted.current) return;
    if (status.status === "fulfilled" && status.value) {
      const answer = status.value.startedWithProvider;
      setStartedWithProvider((known) => answer ?? known ?? false);
    }
    if (view.status === "fulfilled") setProviderView(view.value);
    // An unreadable setting reads the same as none, unless main could not answer yet: right
    // after a reload its handlers are bound again only once the page has loaded (#180).
    else if (!mainAnswers) return;
    setProviderLoaded(true);
  }, [transport]);

  useEffect(() => {
    void refreshProvider(runtimeReadies > 0);
  }, [refreshProvider, runtimeReadies]);

  // The local runtime stopped under a run (#58): the run ends on screen with an
  // ending now, and nothing still on its way from the old runtime is added.
  // The ending is final: an inferred one would wait for the stream's own
  // `run-terminated`, which only the stopped runtime could send, so the next
  // run's reply would be put before it, into this run's reply, and that run's
  // end would replace this ending instead of closing its own run.
  const endRunForLostRuntime = useCallback(() => {
    if (!runActive.current) return;
    runActive.current = false;
    stopPressed.current = false;
    setState((current) =>
      streamOpened(
        runSettled(current, {
          reason: "unrecoverable-error",
          cause: "runtime-lost",
          source: "outcome",
        }),
      ),
    );
  }, []);

  /** The capabilities belong to the runtime that listed them; its late answers are dropped too (#59). */
  const forgetCapabilities = useCallback(() => {
    capabilityRequests.current.settled = capabilityRequests.current.sent;
    setCapabilities(null);
  }, []);

  /** A runtime that is on its way has not answered yet, whatever happened before. */
  const awaitListsAgain = useCallback(() => {
    const again = (current: ListState) => (current === "failed" ? "loading" : current);
    setSessionsState(again);
    setWorkspacesState(again);
  }, []);

  /** There is no local runtime: main said so in an event, or in reply to the status request (#96). */
  const runtimeFailed = useCallback(
    (failure: { reason?: unknown; diagnostic?: unknown; recovery?: unknown }) => {
      runtimeDown.current = true;
      runtimeLosses.current += 1;
      forgetFileChangeGrant();
      forgetCapabilities();
      giveUpLoadingLists();
      endRunForLostRuntime();
      setRestartingRuntime(false);
      setRuntimeRecovery(typeof failure.recovery === "string" ? failure.recovery : null);
      const { reason } = failure;
      const diagnostic =
        typeof failure.diagnostic === "string" && failure.diagnostic.trim()
          ? failure.diagnostic
          : null;
      const known = isRuntimeFailureReason(reason);
      const incompatible = known
        ? reason === "incompatible"
        : diagnostic?.toLocaleLowerCase().includes("incompatible");
      setPhase(incompatible ? "incompatible" : "unavailable");
      setRuntimeDiagnostic(
        known
          ? { key: `runtime.failed.${reason}` }
          : diagnostic
            ? { text: diagnostic }
            : { key: "runtime.unavailableRestart" },
      );
    },
    [endRunForLostRuntime, forgetCapabilities, forgetFileChangeGrant, giveUpLoadingLists],
  );

  useEffect(() => {
    const api = window.loopplaneDesktop;
    if (!api?.app?.subscribeStatus) {
      if (!transport) {
        setRuntimeDiagnostic({ key: "runtime.unavailable" });
        giveUpLoadingLists();
      }
      return;
    }
    return api.app.subscribeStatus((event) => {
      const value = event as {
        method?: unknown;
        params?: { state?: unknown; reason?: unknown; diagnostic?: unknown; recovery?: unknown };
      };
      if (value.method !== "runtime.state" || !mounted.current) {
        return;
      }
      if (value.params?.state === "ready") {
        runtimeWords.current += 1;
        // A runtime that comes back is a new process: the conversation handle
        // the transport held belonged to the one that stopped.
        if (runtimeDown.current) {
          transport?.resetConnection?.();
          forgetCapabilities();
          awaitListsAgain();
        }
        runtimeDown.current = false;
        setRuntimeReadies((count) => count + 1);
        setRuntimeRecovery(null);
        setRestartingRuntime(false);
        setPhase("ready");
        setRuntimeDiagnostic(null);
        void refreshLists();
        return;
      }
      if (value.params?.state === "starting") {
        // Said to a page that was reloaded while the runtime starts: its own status request
        // may have been refused, which reads as unavailable.
        runtimeWords.current += 1;
        setPhase("starting");
        awaitListsAgain();
        return;
      }
      if (value.params?.state !== "failed") {
        return;
      }
      runtimeWords.current += 1;
      runtimeFailed(value.params);
    });
  }, [transport, refreshLists, awaitListsAgain, forgetCapabilities, giveUpLoadingLists, runtimeFailed]);

  useEffect(() => {
    if (
      !transport ||
      initialPhase === "unavailable" ||
      initialPhase === "incompatible"
    ) {
      return;
    }
    let cancelled = false;
    const words = runtimeWords.current;
    const outOfDate = () => cancelled || !mounted.current || runtimeWords.current !== words;
    void (async () => {
      try {
        const status = await transport.status?.();
        if (outOfDate()) return;
        if (status && status.ready === false) {
          if (status.failure) runtimeFailed(status.failure);
          else setPhase("starting");
          return;
        }
        setPhase((current) => (current === "starting" ? "ready" : current));
        setRuntimeDiagnostic(null);
        setRuntimeReadies((count) => count + 1);
        await refreshLists();
      } catch {
        if (!outOfDate()) {
          setPhase("unavailable");
          giveUpLoadingLists();
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [initialPhase, transport, refreshLists, giveUpLoadingLists, runtimeFailed]);

  // Keep renderer draft pane-local and on transport only (never durable).
  useEffect(() => {
    transport?.setDraft?.(input);
    if (focusedPane) {
      setPaneWorkspace((ws) => setPaneDraft(ws, focusedPane.paneId, input));
    }
  }, [input, transport, focusedPane?.paneId]);

  // Open/focus a pane when active session changes.
  useEffect(() => {
    if (!activeSessionId) return;
    const showSessionPane = (ws: PaneWorkspaceState): PaneWorkspaceState => {
      const existing = ws.panes.find((p) => p.sessionId === activeSessionId);
      if (existing) return focusPane(ws, existing.paneId);
      const title = paneTitleFor(activeSessionId);
      // A conversation started from a pane with no session yet stays in that
      // pane, which already holds the lease, instead of opening a second one.
      const owner = ws.panes.find((p) => p.paneId === ws.leaseOwnerPaneId);
      if (owner && owner.sessionId === null) {
        return assignPaneSession(ws, owner.paneId, {
          sessionId: activeSessionId,
          title,
        });
      }
      return openPane(ws, {
        paneId: `pane-${activeSessionId}`,
        sessionId: activeSessionId,
        title,
      });
    };
    setPaneWorkspace((current) => {
      const ws = showSessionPane(current);
      // The conversation the user switched to is the one they type in next.
      const pane = ws.panes.find((p) => p.sessionId === activeSessionId);
      return pane ? claimForPane(ws, pane.paneId).state : ws;
    });
  }, [activeSessionId, sessions]);

  // A title that arrives later, or another language renames the tab too.
  useEffect(() => {
    setPaneWorkspace((current) => {
      let changed = false;
      const panes = current.panes.map((pane) => {
        if (!pane.sessionId) return pane;
        const title = paneTitleFor(pane.sessionId);
        if (title === pane.title) return pane;
        changed = true;
        return { ...pane, title };
      });
      return changed ? { ...current, panes } : current;
    });
  }, [sessions, newNames, activeSessionId, locale]);

  // Host-authoritative inspection projection (T065/T066 subset).
  useEffect(() => {
    const host = presentationHost.current;
    if (!host || !activeSessionId) {
      setInspection(null);
      setAgentControls(null);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const [insp, ac] = await Promise.all([
          host.getInspection(activeSessionId),
          host.getAgentControls(activeSessionId),
        ]);
        if (cancelled || !mounted.current) return;
        setInspection(insp);
        setAgentControls(ac);
      } catch {
        if (!cancelled && mounted.current) {
          setInspection(null);
          setAgentControls(null);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeSessionId]);

  // The capabilities are the runtime's, so they are asked for with no conversation open too
  // (#59), and again when another one opens, as what they report may have changed. A request
  // sent during a run is answered when the run ends, so the list shown stays until then.
  useEffect(() => {
    const host = presentationHost.current;
    if (!host || runtimeReadies === 0) return;
    const requests = capabilityRequests.current;
    const request = ++requests.sent;
    setCapabilitiesFailed(false);
    void host.getCapabilities().then(
      (listed) => {
        if (!mounted.current || request <= requests.settled) return;
        requests.settled = request;
        setCapabilities(listed);
      },
      () => {
        if (mounted.current && request === requests.sent) setCapabilitiesFailed(true);
      },
    );
  }, [activeSessionId, runtimeReadies]);

  // 083 Wave 1: cost projection, refetched on session switch and after each
  // run outcome (`outcomeLabel` changes when a run settles).
  useEffect(() => {
    const api = window.loopplaneDesktop;
    if (!api?.cost || !activeSessionId) {
      setSessionCost(null);
      setMonthlyCost(null);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const raw = (await api.cost.get(activeSessionId)) as {
          session?: unknown;
          monthly?: unknown;
        } | null;
        if (cancelled || !mounted.current) return;
        setSessionCost(narrowCostPart(raw?.session));
        setMonthlyCost(narrowCostPart(raw?.monthly));
      } catch {
        if (!cancelled && mounted.current) {
          setSessionCost(null);
          setMonthlyCost(null);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeSessionId, outcomeLabel]);

  // A refused take-over is news until the run ends or another pane is looked at.
  useEffect(() => {
    setPaneNotice(null);
  }, [phase, focusedPane?.paneId]);

  useEffect(() => {
    const host = presentationHost.current;
    if (!showBackupRestore || !activeSessionId || !host) {
      setAuditEntries([]);
      setAuditLoading(false);
      setAuditFailed(false);
      return;
    }
    let cancelled = false;
    setAuditEntries([]);
    setAuditLoading(true);
    setAuditFailed(false);
    void host
      .getTurnAudit(activeSessionId)
      .then((page) => {
        if (!cancelled && mounted.current) setAuditEntries(page.entries);
      })
      .catch(() => {
        if (!cancelled && mounted.current) setAuditFailed(true);
      })
      .finally(() => {
        if (!cancelled && mounted.current) setAuditLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeSessionId, showBackupRestore]);

  async function invokeCapabilityAction(capabilityId: string, action: string) {
    const host = presentationHost.current;
    if (!host) return;
    try {
      setCapabilities(await host.invokeCapabilityAction(capabilityId, action));
    } catch {
      // The host action allowlist remains authoritative; retain the last safe projection.
    }
  }

  const applyEvent = useCallback((event: RawEvent) => {
    // A run the person stopped ends with the runtime's own "cancelled"; the ending is theirs
    // only when they pressed Stop, so a cancel the runtime made on its own is not claimed.
    const byUser =
      event.type === "run-terminated" &&
      stopPressed.current &&
      (event.payload as { reason?: string })?.reason === "cancelled";
    setState((current) => (byUser ? markEndingByUser(reduce(current, event)) : reduce(current, event)));
    if (event.type === "run-terminated") stopPressed.current = false;
    if (event.type === "approval-requested" || event.type === "question-asked") {
      setPhase("running");
      runActive.current = true;
      return;
    }
    if (event.type === "run-terminated") {
      const reason =
        typeof (event.payload as { reason?: string })?.reason === "string"
          ? (event.payload as { reason: string }).reason
          : "completed";
      setOutcomeLabel(reason);
      setPhase("outcome");
      runActive.current = false;
    }
  }, []);

  /**
   * Send a message, or answer false when it cannot be sent now. The answer
   * comes at once, so the composer keeps the text of a message that was not taken (#108); the
   * run goes on in `runMessage`.
   */
  function send(prompt: string): boolean {
    if (!transport || !prompt.trim()) return false;
    // Read now, not from this render: a switch or a run may have started since (#20).
    if (switchesPending.current > 0 || runActive.current) return false;
    if (
      phase === "unavailable" ||
      phase === "incompatible" ||
      phase === "running" ||
      phase === "cancelling" ||
      phase === "starting"
    ) {
      return false;
    }
    // Ensure focused pane holds the single interactive lease (presentation).
    // After New session the focused pane still shows the previous session, so
    // the new conversation gets a pane of its own. No run is active here, so
    // the lease is free to move to the pane the prompt was typed in.
    const startsNewConversation =
      activeSessionId === null && Boolean(focusedPane?.sessionId);
    const reusedPane = startsNewConversation ? null : focusedPane;
    const paneId =
      reusedPane?.paneId ??
      (startsNewConversation
        ? `pane-new-${++newPaneSeq.current}`
        : activeSessionId
          ? `pane-${activeSessionId}`
          : "pane-main");
    const claimed = claimForPane(
      reusedPane
        ? paneWorkspace
        : openPane(paneWorkspace, {
            paneId,
            sessionId: activeSessionId,
            title: t("pane.sessionTitle"),
          }),
      paneId,
    );
    if (!claimed.ok) {
      setPhase("error");
      setOutcomeLabel(
        t("pane.otherInteractive", {
          pane: claimed.ownerPaneId ?? t("pane.unknownOwner"),
        }),
      );
      return false;
    }
    setPaneWorkspace(claimed.state);

    setPhase("starting");
    stopPressed.current = false;
    setOutcomeLabel(null);
    setRemovedFolderLabel(null);
    setTranscriptProblem(null);
    setStoppedByReload((stopped) => (stopped?.session_id === activeSessionId ? null : stopped));
    forkingNow.current = null;
    placeChosen.current = true;
    setState((current) => userPrompt(current, prompt));
    runActive.current = true;
    void runMessage(transport, prompt);
    return true;
  }

  /**
   * Name a new conversation after its first message, as the web app does. Asked for while the
   * run goes on, so that the name is stored after it even when the window is reloaded meanwhile.
   */
  async function nameConversation(transport: SidecarTransport, sessionId: string, prompt: string): Promise<void> {
    const name = titleFromPrompt(prompt);
    if (!name) return;
    setNewNames((names) => ({ ...names, [sessionId]: name }));
    try {
      await transport.renameSession(sessionId, name);
    } catch {
      // Naming is a convenience: the plain name says enough, and the message goes on.
      if (mounted.current) setNewNames(({ [sessionId]: _, ...others }) => others);
    }
  }

  /** The run of a message `send` took; it settles when the run has ended. */
  async function runMessage(transport: SidecarTransport, prompt: string): Promise<void> {
    // Also once another runtime is ready: nothing this run still brings belongs there (#96).
    const losses = runtimeLosses.current;
    const lost = () => runtimeDown.current || runtimeLosses.current !== losses;
    // A folder found unusable is left out until it checks out again, so a
    // plain message still gets a reply (FR-006): the sidecar refuses to open a
    // conversation with a workspace whose folder is gone.
    let workspaceId = selectedWorkspaceId ?? undefined;
    if (workspaceId && unusableWorkspaceIds.has(workspaceId)) {
      if (!(await checkWorkspace(workspaceId))) workspaceId = undefined;
      if (!mounted.current) return;
    }
    // Filled inside `runOnce`; an object so TypeScript does not narrow it.
    const seen: { lastEvent: RawEvent | null; toolStepFailed: boolean } = {
      lastEvent: null,
      toolStepFailed: false,
    };
    const runOnce = async (scope: string | undefined) => {
      if (activeSessionId && !transport.activeSessionId) {
        await transport.resume(activeSessionId, scope);
      }
      if (!mounted.current) return;
      setPhase("running");
      for await (const event of transport.run(prompt, {
        workspaceId: scope,
        ...(permissionModeDraft === null
          ? {}
          : { permissionMode: permissionModeDraft }),
      })) {
        if (!mounted.current || lost()) break;
        // The run's conversation exists from its first event: the list marks it as open
        // while it runs, not only once the run has ended.
        if (seen.lastEvent === null && transport.activeSessionId) {
          setActiveSessionId(transport.activeSessionId);
          if (activeSessionId === null) void nameConversation(transport, transport.activeSessionId, prompt);
        }
        seen.lastEvent = event;
        if (
          event.type === "tool-call-completed" &&
          (event.payload as { outcome?: unknown })?.outcome === "failure"
        ) {
          seen.toolStepFailed = true;
        }
        applyEvent(event);
      }
    };
    try {
      try {
        await runOnce(workspaceId);
      } catch (error) {
        // Refused before any event arrived: if the folder is the cause, send
        // the same message once more without it.
        if (
          !workspaceId ||
          seen.lastEvent !== null ||
          !mounted.current ||
          lost() ||
          (await checkWorkspace(workspaceId))
        ) {
          throw error;
        }
        workspaceId = undefined;
        await runOnce(undefined);
      }
      if (!mounted.current) return;
      if (lost()) {
        // Its run was ended when the runtime stopped; one that goes on now is another.
        if (runtimeDown.current) endRunForLostRuntime();
        return;
      }
      if (workspaceId && seen.toolStepFailed) await checkWorkspace(workspaceId);
      if (mounted.current && transport.activeSessionId) {
        setActiveSessionId(transport.activeSessionId);
      }
      if (mounted.current && runActive.current) {
        if (
          seen.lastEvent?.type === "approval-requested" ||
          seen.lastEvent?.type === "question-asked"
        ) {
          setPhase("running");
        } else if (seen.lastEvent?.type !== "run-terminated") {
          setPhase("outcome");
          runActive.current = false;
          setState(lastRunOver);
        }
      }
      // A completed transport run proves the Host accepted this one-run option.
      setPermissionModeDraft(null);
      await refreshLists();
    } catch {
      if (!mounted.current) return;
      // Another runtime is ready: the failure is the lost one's, and was shown when it stopped.
      if (lost() && !runtimeDown.current) return;
      // A request can fail before main's word that the runtime stopped arrives:
      // ask main, so a lost runtime is not shown as a retryable send (#58).
      if (!runtimeDown.current) {
        const status = await transport.status?.().catch(() => null);
        if (!mounted.current) return;
        if (status?.ready === false) {
          runtimeDown.current = true;
          setRuntimeRecovery((current) => current ?? "restart_runtime");
        }
      }
      if (runtimeDown.current) {
        endRunForLostRuntime();
        setPhase((current) => (current === "incompatible" ? current : "unavailable"));
        return;
      }
      runActive.current = false;
      setState((current) => errored(lastRunOver(current)));
      setPhase("error");
    }
  }

  /** The line goes only once the runtime says the grant is off; otherwise it stays and says so. */
  async function takeBackFileChangeGrant() {
    if (!transport) return;
    // The next message may move the conversation to a new subscription meanwhile.
    const opening = transport.activeOpening;
    const stillThere = () => mounted.current && transport.activeOpening === opening;
    setGrantTakeBack("pending");
    try {
      await transport.revokeFileChangeGrant();
    } catch {
      if (stillThere()) setGrantTakeBack("failed");
      return;
    }
    if (stillThere()) forgetFileChangeGrant();
  }

  async function restartRuntime() {
    const restart = window.loopplaneDesktop?.app?.restartRuntime;
    if (!restart || restartingRuntime) return;
    setRestartingRuntime(true);
    try {
      // The outcome arrives as a runtime.state event; this only settles the button.
      await restart();
    } catch {
      /* the button comes back; main reports the cause as a runtime.state event */
    } finally {
      if (mounted.current) setRestartingRuntime(false);
    }
  }

  /** Take a folder out of LoopPlane; its files are not touched (096 FR-009 to FR-012). */
  async function removeFolder(workspaceId: string) {
    if (!transport) return;
    const removed = workspaces.find((workspace) => workspace.id === workspaceId);
    try {
      await transport.removeWorkspace(workspaceId);
    } catch {
      // Refused (a run holds the profile): the list shows what is still bound.
      await refreshLists();
      return;
    }
    if (!mounted.current) return;
    // A probe answered after this point must not bring the folder back.
    workspacesRef.current = workspacesRef.current.filter(
      (workspace) => workspace.id !== workspaceId,
    );
    if (selectedWorkspaceId === workspaceId) {
      keepNoFolder.current = true;
      setSelectedWorkspaceId(null);
    }
    setUnusableWorkspaceIds((current) => {
      if (!current.has(workspaceId)) return current;
      const next = new Set(current);
      next.delete(workspaceId);
      return next;
    });
    if (removed) setRemovedFolderLabel(removed.label);
    await refreshLists();
  }

  /** Pick the folder again for one that moved or went missing, then check it (096; #32). */
  function relinkFolder(workspaceId: string) {
    void transport
      ?.chooseAndRelinkWorkspace(workspaceId)
      .then(() => checkWorkspace(workspaceId))
      .then(refreshLists);
  }

  /** Choose a folder and bind it; a bound folder turns the automatic pick back on. */
  async function bindFolder() {
    const bound = await transport?.chooseAndBindWorkspace();
    // A cancelled picker answers nothing, and then nothing changed.
    if (bound !== null && bound !== undefined) keepNoFolder.current = false;
    await refreshLists();
  }

  function cancelRun() {
    if (!transport || !runActive.current) return;
    stopPressed.current = true;
    setPhase("cancelling");
    // A step with no result is cancelled, whether or not its dialog was open.
    const unfinished = state.entries.flatMap((entry) =>
      entry.kind === "tool" && entry.outcome === undefined ? [entry.callId] : [],
    );
    if (unfinished.length > 0) {
      setCancelledCalls((current) => new Set([...current, ...unfinished]));
    }
    setState((current) => ({
      ...current,
      pendingApproval: undefined,
      pendingQuestion: undefined,
    }));
    transport.cancel();
  }

  // The grant is for the folder the conversation was opened with, which the selection may
  // have left since. The generic stored label is no name to put in a sentence.
  const grantFolder =
    workspaces.find((workspace) => workspace.id === transport?.activeWorkspaceId) ??
    workspaces.find((workspace) => workspace.id === selectedWorkspaceId);
  const grantFolderName = grantFolder && grantFolder.label !== GENERIC_WORKSPACE_LABEL ? grantFolder.label : undefined;

  // What waits for the person sits at the top of the activity column; while settings is open
  // and the column is not drawn, the shell shows it above the settings screen instead.
  const waitingBlock = pendingApproval ? (
    <ApprovalDock
      toolName={pendingApproval.toolName}
      input={pendingApproval.inputSummary}
      askedAt={pendingApproval.askedAt}
      // The answer for a file change is never remembered (095, ADR 0023 D5).
      offerSessionScope={!FILE_CHANGE_TOOLS.has(pendingApproval.toolName)}
      // Enter on a freshly docked approval must not approve a file write.
      initialFocus="deny"
      // The run's own stop lives in the block too (FR-015). It is not a Deny.
      onStopRun={cancelRun}
      // Offered only where the request speaks of it (ADR 0031 D7).
      sessionGrant={
        pendingApproval.sessionGrantOffered === undefined
          ? undefined
          : { request: pendingApproval.requestId, offered: pendingApproval.sessionGrantOffered, folder: grantFolderName }
      }
      onDecide={(decision) => {
        // `session` goes out only where the request offers the grant, and only with a yes. For
        // every other tool the answer covers its own request, as before (ADR 0031 D1, D2).
        if (decision.allow && decision.scope === "session" && pendingApproval.sessionGrantOffered) {
          transport?.answerApproval(pendingApproval.requestId, true, "session");
        } else {
          transport?.answerApproval(pendingApproval.requestId, decision.allow);
        }
        // Clears the prompt and, on deny, marks the call's row as refused
        // by the person: the runtime reports a denial as a plain failure.
        setState((current) => approvalDecided(current, decision, pendingApproval.callId));
      }}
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
          <button type="button" className="dock-stop" onClick={cancelRun}>
            {t("dialog.stopRun")}
          </button>
        </div>
      </div>
    </section>
  ) : pendingQuestion ? (
    <QuestionDock
      prompt={pendingQuestion.prompt}
      options={pendingQuestion.options}
      // The question event does not say, and the desktop answers with one (096 FR-021).
      multiple={false}
      onStopRun={cancelRun}
      onAnswer={(answers) => {
        transport?.answerQuestion(pendingQuestion.requestId, answers);
        setState((current) => ({ ...current, pendingQuestion: undefined }));
      }}
      onClose={() => setClosedQuestionId(pendingQuestion.requestId)}
    />
  ) : null;

  /** Run a conversation switch after the one before it (see `conversationSwitch`). */
  function switchConversation(task: () => Promise<void>): Promise<void> {
    placeChosen.current = true;
    switchesPending.current += 1;
    setSwitching(true);
    const next = conversationSwitch.current.then(task).finally(() => {
      switchesPending.current -= 1;
      if (switchesPending.current === 0 && mounted.current) setSwitching(false);
    });
    conversationSwitch.current = next.catch(() => undefined);
    return next;
  }

  function selectSession(sessionId: string): Promise<void> {
    forkingNow.current = null;
    return switchConversation(async () => {
      if (!transport || runActive.current || !mounted.current) return;
      // Switching session keeps unsent draft in transport until cleared/sent.
      if (transport.activeSubscriptionId) {
        await transport.release();
      }
      setActiveSessionId(sessionId);
      setState(initialState);
      setCancelledCalls(new Set());
      setPhase("ready");
      setOutcomeLabel(null);
      setTranscriptProblem(null);
      await showTranscript(sessionId);
    });
  }

  /**
   * Show what was said in a past conversation (#20). The runtime has the history of a
   * conversation it has open, which after a relaunch is none, so the conversation is opened
   * first and let go once read: an open conversation holds the profile, and backup and
   * restore wait for it. The next message opens it again, with the folder then bound.
   * A conversation that can be neither opened nor read is said so and left unselected; one
   * that opens but cannot be read is said so and stays selected.
   */
  async function showTranscript(sessionId: string) {
    if (!transport) return;
    let opened = true;
    try {
      await transport.resume(sessionId);
    } catch {
      // A conversation still open in this runtime can be read without it.
      opened = false;
    }
    let said: ConversationEntry[] | null = null;
    try {
      said = transcriptEntries(await transport.sessionHistory(sessionId));
    } catch {
      said = null;
    }
    if (transport.activeSubscriptionId) await transport.release();
    if (!mounted.current) return;
    if (said === null) {
      setTranscriptProblem(opened ? "read" : "open");
      if (!opened) setActiveSessionId(null);
      return;
    }
    if (said.length === 0) return;
    const entries = said;
    setState((current) => (current.entries.length > 0 ? current : { ...current, entries }));
  }

  // Main answers once the old page's run has ended. A question that failed is asked again when
  // the runtime next says it is ready.
  useEffect(() => {
    if (runtimeReadies === 0 || askedForStopped.current) return;
    askedForStopped.current = true;
    void (async () => {
      try {
        const stopped = await transport?.takeStoppedByReload?.();
        if (!stopped || !mounted.current) return;
        setStoppedByReload(stopped);
        if (!placeChosen.current) await selectSession(stopped.session_id);
      } catch {
        askedForStopped.current = false;
      }
    })();
  }, [runtimeReadies]);

  function newSession(): Promise<void> {
    forkingNow.current = null;
    return switchConversation(async () => {
      if (!transport || runActive.current || !mounted.current) return;
      if (transport.activeSubscriptionId) {
        await transport.release();
      }
      setActiveSessionId(null);
      setState(initialState);
      setCancelledCalls(new Set());
      setPhase("ready");
      setOutcomeLabel(null);
      setTranscriptProblem(null);
    });
  }

  /**
   * Fork a conversation and open the new one (ADR 0029 D11): at the shown message with this index,
   * or the whole of it. While a run is active no other conversation opens, so it is only listed.
   */
  async function forkSession(sessionId: string, index?: number) {
    if (!transport || forkingNow.current) return;
    const mine = {};
    forkingNow.current = mine;
    placeChosen.current = true;
    setTranscriptProblem(null);
    const stillHere = () => mounted.current && forkingNow.current === mine;
    const { entries } = state;
    try {
      const sequence =
        index === undefined
          ? 0
          : shownPosition(entries, index) ??
            recordedPosition(entries, index, recordedInHistory(await transport.sessionHistory(sessionId)));
      if (sequence === undefined) {
        if (stillHere()) setTranscriptProblem("forkUnfinished");
        return;
      }
      const forked = (await transport.forkSession(sessionId, true, sequence)) as { session_id: string };
      await refreshLists();
      if (stillHere() && !runActive.current) void selectSession(forked.session_id);
    } catch (error) {
      if (stillHere()) setTranscriptProblem(forkProblem(error));
    } finally {
      if (forkingNow.current === mine) forkingNow.current = null;
    }
  }

  /** Open the confirm dialog for a conversation, or close it; an earlier reason goes with it. */
  function askToDelete(sessionId: string | null) {
    setDeleteProblem(null);
    setConfirmDeleteId(sessionId);
  }

  async function deleteSession(sessionId: string) {
    if (!transport || deletingId !== null) return;
    setDeleteProblem(null);
    setDeletingId(sessionId);
    try {
      await transport.deleteSession(sessionId, true);
    } catch (error) {
      setDeleteProblem({ id: sessionId, key: deleteProblemKey(error) });
      return;
    } finally {
      setDeletingId(null);
    }
    // Another conversation may have been picked while this one was deleted.
    setConfirmDeleteId((current) => (current === sessionId ? null : current));
    conversationNotes.forget(sessionId);
    if (openSessionId.current === sessionId) await newSession();
    await refreshLists();
  }

  const blocked =
    phase === "unavailable" ||
    phase === "incompatible" ||
    phase === "running" ||
    phase === "cancelling" ||
    phase === "starting" ||
    switching;

  const ending = endingOf(state);
  const ended = ending ? endedStateOf(ending.reason, ending.byUser, ending.cause) : undefined;
  // A natural completion reads "limited" only when its reply was cut off, and a cancelled run
  // reads "failed" only when a rule blocked its message.
  const wordedCause: WordedCause | undefined =
    ending?.reason === "natural-completion" && ended === "limited"
      ? "cut"
      : ending?.reason === "cancelled" && ended === "failed"
        ? "blocked"
        : undefined;

  /** Which ending the status chip's dot shows once a run is over; the words beside it say it too. */
  const endingKind =
    phase === "outcome"
      ? outcomeEnding(outcomeLabel, wordedCause)
      : undefined;

  const statusText = (() => {
    switch (phase) {
      case "unavailable":
        return t("runtime.unavailable");
      case "incompatible":
        return t("runtime.incompatible");
      case "starting":
        return t("status.startingInteraction");
      case "running":
        return t("status.running");
      case "cancelling":
        return t("status.cancelling");
      case "outcome":
        return outcomeLabel
          ? t("status.outcome", { reason: outcomeText(outcomeLabel, t, wordedCause) })
          : t("status.runFinished");
      case "error":
        return t("runtime.retry");
      default:
        return t("runtime.usable");
    }
  })();

  // Refresh the local view after a save so the banner clears without a restart.
  const providerSettingsPort: ProviderSettingsPort = {
    get: async () => window.loopplaneDesktop?.providers?.get() ?? null,
    save: async (input) => {
      const result = await window.loopplaneDesktop!.providers.save(input);
      await refreshProvider();
      return result;
    },
    clear: async () => {
      const result = await window.loopplaneDesktop!.providers.clear();
      await refreshProvider();
      return result;
    },
    restart: async () => window.loopplaneDesktop!.providers.restart(),
    catalog: async () =>
      (await window.loopplaneDesktop?.providers?.catalog()) ?? [],
  };

  function openProviderSettings() {
    setSettingsTabId("providers");
    setShowBackupRestore(false);
    setShowSettings(true);
  }

  const rail = (
    <IconRail
      onNewConversation={() => {
        conversationPanel.dismissIfOverlay();
        setShowSettings(false);
        setShowBackupRestore(false);
        void newSession();
      }}
      newConversationCurrent={!showSettings && !showBackupRestore && activeSessionId === null}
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
        setShowBackupRestore(false);
        setShowSettings((open) => !open);
        conversationPanel.dismissIfOverlay();
      }}
      settingsOpen={showSettings}
    >
      <RailPrefs />
    </IconRail>
  );

  // The conversation a first run opened is the runtime's before the list is read again: list it
  // from its first event on, so the sidebar does not say there are none while it works (#62).
  const listedSessions: SessionSummaryView[] = (
    activeSessionId && !sessions.some((session) => session.session_id === activeSessionId)
      ? [{ session_id: activeSessionId, title: null }, ...sessions]
      : sessions
  ).map((session) => ({ ...session, title: nameOf(session, session.session_id) }));

  // Before that first event the conversation has no id the window may use: the runtime may still
  // refuse it. The list shows a row for it from what is known already (#109). "starting" alone is
  // also a runtime coming up, so the message has to be this window's own, still running.
  const conversationStarting =
    activeSessionId === null &&
    state.status === "running" &&
    (phase === "starting" || phase === "running" || phase === "cancelling");

  const leftSidebar = (
    <SessionSidebar
      sessions={listedSessions}
      sessionsState={sessionsState}
      workspacesState={workspacesState}
      notes={conversationNotes.notes}
      activeRunState={runState}
      startingRunState={conversationStarting ? runState : undefined}
      // A folder found unusable shows the existing "Folder missing" state
      // instead of the stale "Ready" the list still reports.
      workspaces={workspaces.map((workspace) =>
        unusableWorkspaceIds.has(workspace.id)
          ? { ...workspace, availability: "missing" }
          : workspace,
      )}
      activeSessionId={activeSessionId}
      selectedWorkspaceId={selectedWorkspaceId}
      busy={blocked}
      onSelectSession={(id) => {
        conversationPanel.dismissIfOverlay();
        setShowSettings(false);
        setShowBackupRestore(false);
        void selectSession(id);
      }}
      onNewSession={() => {
        conversationPanel.dismissIfOverlay();
        setShowSettings(false);
        setShowBackupRestore(false);
        void newSession();
      }}
      onToggleStar={(id, starred) => {
        void transport?.setSessionStarred(id, starred).then(refreshLists);
      }}
      onDeleteSession={askToDelete}
      onForkSession={(id) => {
        conversationPanel.dismissIfOverlay();
        setShowSettings(false);
        setShowBackupRestore(false);
        void forkSession(id);
      }}
      onBindWorkspace={() => void bindFolder()}
      onRelinkWorkspace={relinkFolder}
      onSelectWorkspace={(id) => {
        keepNoFolder.current = false;
        setRemovedFolderLabel(null);
        setSelectedWorkspaceId(id);
      }}
      onRemove={(id) => void removeFolder(id)}
      onOpenBackup={() => {
        setShowSettings(false);
        setShowBackupRestore(true);
      }}
    />
  );

  const boundWorkspace =
    workspaces.find((workspace) => workspace.id === selectedWorkspaceId) ?? null;
  const activeSessionTitle = activeSessionId
    ? titleOf(activeSessionId)
    : t("header.newSession");
  const runtimeBroken =
    phase === "unavailable" || phase === "incompatible" || phase === "error";
  const runtimeDiagnosticText =
    runtimeDiagnostic === null
      ? null
      : "key" in runtimeDiagnostic
        ? t(runtimeDiagnostic.key)
        : runtimeDiagnostic.text;
  const postureKey = permissionPostureLabel(agentControls, { fileChangesGranted });
  // A mode with no posture phrase comes back as its own id: say it with the word Agent
  // controls uses, and leave one that has no word there as the runtime wrote it.
  const permissionPosture = !postureKey
    ? null
    : t(postureKey) === postureKey
      ? statusLabel(t, postureKey)
      : t(postureKey);
  /** An action id the host sends, in words; an id this window has none for is shown as it came. */
  const actionWord = (action: string): string => {
    const key = `capability.action.${action}`;
    const word = t(key);
    return word === key ? action : word;
  };
  const displayCapabilities =
    capabilities?.map((capability) => {
      const key = CAPABILITY_LABEL_KEYS[capability.id];
      const named = key ? { ...capability, label: t(key) } : capability;
      return { ...named, actions: capability.actions.map(actionWord) };
    }) ?? null;
  const footItems = inspectionFootItems({
    t,
    model: providerView?.modelId,
    cost: sessionCost,
    monthly: monthlyCost,
    folder: boundWorkspace ? workspaceDisplayName(boundWorkspace.label, t).full : null,
    inspection,
    agentControls,
    fileChangesGranted,
    capabilities: displayCapabilities,
  });
  const footCost = footItems.find((item) => item.id === "cost")?.value ?? null;

  /** The header shows this; `statusText` stays the accessible name (see C1). */
  const shortStatusText = (() => {
    switch (phase) {
      case "unavailable":
      case "incompatible":
        return t("status.runtimeUnavailable");
      case "starting":
        return t("status.starting");
      case "running":
        return t("status.running");
      case "cancelling":
        return t("status.cancelling");
      case "error":
        return t("status.disconnected");
      case "outcome":
        // A clean finish says "Finished". Any other terminal reason stays visible
        // in words rather than being smoothed into "Finished"; the exact reason
        // also remains in Inspection.
        return outcomeText(outcomeLabel, t, wordedCause);
      default:
        return t("status.ready");
    }
  })();

  // 083 Wave 4: sidecar-backed service adapters for the shared settings
  // panels. The preload facade is frozen at injection, so its identity is a
  // stable memo dependency.
  const capabilityBridge = window.loopplaneDesktop?.capabilityManagement ?? null;
  const mcpService = useMemo(
    () => (capabilityBridge ? createMcpSettingsService(capabilityBridge) : null),
    [capabilityBridge],
  );
  const skillService = useMemo(
    () => (capabilityBridge ? createSkillSettingsService(capabilityBridge) : null),
    [capabilityBridge],
  );
  const memoryService = useMemo(
    () =>
      capabilityBridge ? createMemorySettingsService(capabilityBridge) : null,
    [capabilityBridge],
  );
  const governanceBridge = window.loopplaneDesktop?.governance ?? null;
  const scheduleService = useMemo(
    () =>
      governanceBridge ? createScheduleSettingsService(governanceBridge) : null,
    [governanceBridge],
  );
  const workspaceContextService = useMemo(
    () =>
      governanceBridge
        ? createWorkspaceSettingsService(governanceBridge)
        : null,
    [governanceBridge],
  );
  const modelDefaultService = useMemo(
    () =>
      governanceBridge
        ? createModelDefaultSettingsService(governanceBridge)
        : null,
    [governanceBridge],
  );

  /** The prompt a "regenerate" would resend; null when there is nothing to. */
  const lastUserPrompt =
    [...state.entries].reverse().find((entry) => entry.kind === "user")?.text ??
    null;
  /** As long as the history gives at most: the rest of the message may be missing. */
  const lastPromptCut = Array.from(lastUserPrompt ?? "").length >= HISTORY_TEXT_LIMIT;

  // 083 Wave 6 (ADR 0017): a leading "/" is answered locally by the shared
  // CommandRegistry over the sidecar — a user/assistant entry pair with no run,
  // no model round-trip, no Gateway, no Event Bus. Anything else is a prompt,
  // byte-identical to before.
  async function runHostCommand(text: string): Promise<void> {
    forkingNow.current = null;
    placeChosen.current = true;
    const api = window.loopplaneDesktop;
    let answer = t("command.unavailable");
    try {
      if (api?.command) {
        const raw = (await api.command.execute(text, activeSessionId)) as {
          text?: unknown;
        } | null;
        if (raw && typeof raw.text === "string") answer = raw.text;
      }
    } catch {
      // The fixed public fallback above already covers a failed invoke.
    }
    setState((current) => ({
      ...current,
      entries: [
        ...current.entries,
        { kind: "user", text },
        { kind: "assistant", text: answer },
      ],
    }));
  }

  /** Whether the text was taken: a message `send` refuses was not. */
  function dispatchInput(text: string): boolean {
    if (text.trim().startsWith("/")) {
      void runHostCommand(text.trim());
      return true;
    }
    return send(text);
  }

  function regenerate(): void {
    if (!lastUserPrompt || blocked || !transport) return;
    dispatchInput(lastUserPrompt);
  }

  function submitPrompt(): void {
    if (blocked || !transport) return;
    if (!dispatchInput(input)) return;
    setInput("");
    resetTextareaHeight(promptRef.current);
    transport?.clearDraft?.();
  }

  // A new conversation with no folder says so under its one line; otherwise the same
  // notice sits above the composer, where it has always been.
  const emptyStage = state.entries.length === 0 && phase !== "running" && phase !== "starting";
  const noFolderLine = boundWorkspace ? null : (
    <div className="no-folder-line" role="status" data-testid="no-folder-line">
      <span>{t("composer.toolsOff")}</span>
      <button type="button" onClick={() => void bindFolder()}>
        {t("composer.bindFolder")}
      </button>
    </div>
  );

  const mainBody = (
      <main className="app">
        <header className="desktop-topbar">
          {/* The session, not the application. The app's own name belongs to the
              window title; repeating it here spends the most prominent line in
              the pane on something that never changes. */}
          <h1>{activeSessionTitle}</h1>
          {boundWorkspace ? (
            <span className="folder-label">
              <WorkspaceName label={boundWorkspace.label} />
            </span>
          ) : null}
          <div
            className="runtime-status"
            role="group"
            aria-label="LoopPlane smoke runtime status"
            aria-live="polite"
            data-testid="runtime-status"
            data-ending={endingKind}
          >
            {/* `aria-label` carries the exact phase sentence, which is also what
                the packaged smoke reads: `Wait-RuntimeUsable` matches /usable/
                against this group's descendant accessible names. The visible
                text is the short form a person actually wants. */}
            <span role="status" aria-label={statusText}>
              {shortStatusText}
            </span>
          </div>
          {/* Settings and Backup moved to the sidebar footer, next to the
              workspace they belong with; the header is the session's row. */}
        </header>
        <RuntimeUnavailable active={runtimeBroken}>
          {runtimeBroken ? (
            phase === "error" ? (
              (runtimeDiagnosticText ?? t("runtime.retry"))
            ) : (
              <>
                {runtimeDiagnosticText ?? statusText}
                {phase === "unavailable" &&
                  runtimeRecovery === "restart_runtime" &&
                  window.loopplaneDesktop?.app?.restartRuntime && (
                    <button
                      type="button"
                      className="runtime-restart"
                      disabled={restartingRuntime}
                      onClick={() => void restartRuntime()}
                    >
                      {restartingRuntime
                        ? t("runtime.restarting")
                        : t("runtime.restart")}
                    </button>
                  )}
              </>
            )
          ) : (
            // Healthy: the strip carries what the agent is about to act on —
            // which folder, which model, and how much it may do without asking.
            <span className="session-context">
              <span className="session-context-item">
                {boundWorkspace ? (
                  <>
                    ⌂ <WorkspaceName label={boundWorkspace.label} />
                  </>
                ) : (
                  t("sidebar.noFolder")
                )}
              </span>
              {providerView?.modelId && (
                <span className="session-context-item">
                  {providerView.modelId}
                </span>
              )}
              {permissionPosture && (
                <span className="session-context-item">{permissionPosture}</span>
              )}
              {sessionCost && (
                <span
                  className="session-context-item"
                  data-testid="session-cost"
                  title={t("cost.sessionLabel")}
                >
                  {sessionCostStripText(sessionCost, t)}
                </span>
              )}
            </span>
          )}
        </RuntimeUnavailable>
        {confirmDeleteId && (
          <div className="modal-backdrop">
            <div
              className="confirm-dialog"
              role="dialog"
              aria-label={t("session.deleteConfirm")}
            >
              <p aria-live="polite">
                {t(
                  deleteProblem?.id === confirmDeleteId
                    ? deleteProblem.key
                    : "session.deleteBody",
                )}
              </p>
              <div className="confirm-dialog-actions">
                <button type="button" onClick={() => askToDelete(null)}>
                  {t("dialog.cancel")}
                </button>
                <button
                  type="button"
                  className="danger"
                  disabled={deletingId !== null}
                  onClick={() => void deleteSession(confirmDeleteId)}
                >
                  {t("session.deleteConfirm")}
                </button>
              </div>
            </div>
          </div>
        )}
        {providerLoaded && providerView === null && startedWithProvider === false && (
          // A banner, never a replacement for the conversation: the packaged
          // smoke reads its success marker out of this pane's accessibility
          // subtree, so the message list has to keep rendering here.
          <div className="provider-setup-banner" role="status">
            <span>
              {t("provider.bannerText")}
            </span>
            <button
              type="button"
              className="primary"
              onClick={openProviderSettings}
            >
              {t("provider.bannerAction")}
            </button>
          </div>
        )}
        <MessageList
          entries={state.entries}
          streaming={runState === "streaming"}
          waitingCall={pendingApproval?.callId}
          waitingFor={(pendingApproval ?? pendingQuestion)?.requestId}
          loading={phase === "running" || phase === "starting"}
          emptyNotice={emptyStage ? noFolderLine : null}
          emptyHint={
            !boundWorkspace
              ? t("empty.hintNoFolder")
              : unusableWorkspaceIds.has(boundWorkspace.id)
                ? t("empty.hintFolderUnavailable")
                : t("empty.hintFolder", {
                    folder: workspaceDisplayName(boundWorkspace.label, t).full,
                  })
          }
          // The shared list has supported these since it was extracted; Desktop
          // simply never passed them, so the controls were hidden.
          onFork={
            activeSessionId && transport
              ? (index) => void forkSession(activeSessionId, index)
              : undefined
          }
          onRegenerate={lastUserPrompt && !blocked ? regenerate : undefined}
          canRegenerate={Boolean(lastUserPrompt) && !blocked}
          onRetryFailed={blocked || lastPromptCut ? undefined : regenerate}
          endNote={
            stoppedByReload && stoppedByReload.session_id === activeSessionId && !switching ? (
              <StoppedByReloadNote waiting={stoppedByReload.waiting} />
            ) : null
          }
        />
        {removedFolderLabel !== null && (
          <div className="no-folder-line" role="status" data-testid="folder-removed-notice">
            <span>
              {t("workspace.removedNotice", {
                folder: workspaceDisplayName(removedFolderLabel, t).full,
              })}
            </span>
          </div>
        )}
        {transcriptProblem !== null && (
          <div
            className="no-folder-line"
            role="status"
            data-testid={CONVERSATION_PROBLEMS[transcriptProblem].testId}
          >
            <span>
              {t(CONVERSATION_PROBLEMS[transcriptProblem].key)}
            </span>
          </div>
        )}
        {emptyStage ? null : noFolderLine}
        {boundWorkspace && unusableWorkspaceIds.has(boundWorkspace.id) && (
          <div
            className="no-folder-line"
            role="status"
            data-testid="folder-unavailable-line"
          >
            <span>
              {t("composer.folderUnavailable", {
                folder: workspaceDisplayName(boundWorkspace.label, t).full,
              })}
            </span>
            <button
              type="button"
              disabled={blocked}
              onClick={() => relinkFolder(boundWorkspace.id)}
            >
              {t("composer.relinkFolder")}
            </button>
          </div>
        )}
        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault();
            submitPrompt();
          }}
        >
          {input.trimStart().startsWith("/") && (
            <p className="command-hint" role="status">
              {t("command.hint")} {COMMAND_NAMES.join("  ")}
            </p>
          )}
          <textarea
            // `aria-label` is a fixed packaged-smoke locator, and the smoke fills
            // it through UI Automation's ValuePattern, which a textarea exposes
            // the same way the former input did.
            aria-label="LoopPlane smoke prompt"
            ref={promptRef}
            rows={1}
            placeholder={t("composer.placeholder")}
            value={input}
            disabled={blocked || !transport}
            onChange={(event) => {
              setInput(event.target.value);
              growTextarea(promptRef.current);
            }}
            onKeyDown={(event) => {
              if (!shouldSubmitOnKey(event)) return;
              event.preventDefault();
              submitPrompt();
            }}
          />
          {phase === "running" || phase === "starting" ? (
            // Stop takes the place of Send while a run is going.
            <button
              type="button"
              className="composer-stop"
              disabled={!transport}
              onClick={() => cancelRun()}
            >
              {t("composer.stop")}
            </button>
          ) : (
            <button
              type="submit"
              aria-label="LoopPlane smoke submit"
              disabled={blocked || !transport}
            >
              {t("composer.send")}
            </button>
          )}
        </form>
        {fileChangesGranted ? (
          <FileChangeGrantLine
            folder={grantFolderName}
            pending={grantTakeBack === "pending"}
            failed={grantTakeBack === "failed"}
            onAskAgain={() => void takeBackFileChangeGrant()}
          />
        ) : null}
      </main>
  );

  return (
    <div className="desktop-shell" data-phase={phase}>
      {ownerClosePaneId && (
        <div className="modal-backdrop">
          <div
            className="confirm-dialog"
            role="dialog"
            aria-label={t("pane.closeDialogLabel")}
          >
            <p>{t("pane.closeBody")}</p>
            <div className="confirm-dialog-actions">
              <button type="button" onClick={() => setOwnerClosePaneId(null)}>
                {t("dialog.cancel")}
              </button>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  void (async () => {
                    await transport?.release?.();
                    const next = closePane(
                      releaseLease(paneWorkspace, ownerClosePaneId),
                      ownerClosePaneId,
                    );
                    setPaneWorkspace(next);
                    setOwnerClosePaneId(null);
                    runActive.current = false;
                    setPhase("ready");
                    // Carry on in the pane that is now in front.
                    const shown = getFocusedPane(next)?.sessionId;
                    await (shown ? selectSession(shown) : newSession());
                  })();
                }}
              >
                {t("pane.releaseClose")}
              </button>
            </div>
          </div>
        </div>
      )}
      <CoworkShell
        workspace={paneWorkspace}
        rail={rail}
        leftSidebar={leftSidebar}
        leftSidebarOpen={conversationPanel.open}
        leftSidebarOverlay={conversationPanel.overlay}
        bare={showSettings}
        attention={waitingBlock !== null}
        waiting={waitingBlock}
        onDismissLeftSidebar={() => conversationPanel.setOpen(false)}
        rightSidebar={
          <ActivityColumn
            chat={presentActivityChat(state)}
            top={waitingBlock}
            model={providerView?.modelId}
            showScopeRefusals
            describeToolRow={createToolRowDescriber({ t, locale, cancelledCalls })}
            // Nothing can be retried while there is no runtime to send it to (#58).
            onRetry={
              phase === "unavailable" || phase === "incompatible"
                ? undefined
                : regenerate
            }
            onFollowUp={() => promptRef.current?.focus()}
            onOpenProviderSettings={openProviderSettings}
          >
          <InspectionFoot
            model={providerView?.modelId}
            cost={footCost}
            items={footItems}
            note={paneNotice}
          />
          </ActivityColumn>
        }
        onFocusPane={(paneId) => {
          setPaneWorkspace((ws) => focusPane(ws, paneId));
          const pane = paneWorkspace.panes.find((p) => p.paneId === paneId);
          if (pane?.sessionId) void selectSession(pane.sessionId);
          else if (pane) void newSession();
        }}
        onClosePane={(paneId) => {
          setPaneWorkspace((ws) => closePane(ws, paneId));
        }}
        onRequestInteractive={(paneId) => {
          setPaneWorkspace((ws) => {
            const result = claimForPane(ws, paneId);
            if (!result.ok) {
              setPaneNotice(t("pane.busy", { pane: result.ownerPaneId ?? "?" }));
              return ws;
            }
            return result.state;
          });
        }}
        onConfirmOwnerClose={(paneId) => setOwnerClosePaneId(paneId)}
      >
        {showBackupRestore ? (
          <BackupRestoreView
            host={presentationHost.current}
            auditEntries={auditEntries}
            auditLoading={auditLoading}
            auditFailed={auditFailed}
            onBack={() => setShowBackupRestore(false)}
          />
        ) : showSettings ? (
          <CapabilitySettingsView
            title={t("settings.title")}
            categoriesLabel={t("settings.categories")}
            backLabel={t("settings.back")}
            tabs={[
              { id: "providers", label: t("provider.tab") },
              { id: "capabilities", label: t("settings.tab.capabilities") },
              { id: "agent-controls", label: t("settings.tab.agentControls") },
              { id: "memory", label: t("settings.tab.memory") },
              { id: "skills", label: t("settings.tab.skills") },
              { id: "mcp", label: t("settings.tab.mcp") },
              { id: "workspace", label: t("settings.tab.workspace") },
              { id: "schedules", label: t("settings.tab.schedules") },
              { id: "model-default", label: t("settings.tab.modelDefault") },
            ]}
            initialTabId={settingsTabId}
            capabilities={displayCapabilities}
            capabilitiesPendingText={
              presentationHost.current &&
              !capabilitiesFailed &&
              phase !== "unavailable" &&
              phase !== "incompatible"
                ? t("settings.capabilitiesLoading")
                : undefined
            }
            capabilitiesTabId="capabilities"
            onCapabilityAction={(capabilityId, shown) =>
              // The button says the action in words; the host is sent the id it offered.
              invokeCapabilityAction(
                capabilityId,
                capabilities
                  ?.find((capability) => capability.id === capabilityId)
                  ?.actions.find((action) => actionWord(action) === shown) ?? shown,
              )
            }
            onBack={() => setShowSettings(false)}
            renderTab={(tab) =>
              tab === "providers" ? (
                <ProviderSettings
                  port={providerSettingsPort}
                  runActive={
                    phase === "running" ||
                    phase === "starting" ||
                    phase === "cancelling"
                  }
                />
              ) : tab === "agent-controls" ? (
                <AgentControlsSettings
                  projection={null}
                  hostProjection={agentControls}
                  loading={false}
                  failed={agentControls?.unavailable ?? false}
                  permissionModeDraft={permissionModeDraft}
                  onPermissionModeChange={setPermissionModeDraft}
                  onRefresh={() => undefined}
                  sessionCost={
                    sessionCost
                      ? {
                          usd_spent:
                            sessionCost.status === "priced" ||
                            sessionCost.status === "partially_unpriced"
                              ? sessionCost.usd
                              : null,
                        }
                      : null
                  }
                  monthlyCost={
                    monthlyCost
                      ? {
                          usd_spent:
                            monthlyCost.status === "available"
                              ? monthlyCost.usd
                              : null,
                        }
                      : null
                  }
                />
              ) : tab === "memory" ? (
                memoryService ? (
                  <MemorySettings
                    service={memoryService}
                    canMutate
                    searchable
                  />
                ) : (
                  <p>{t("settings.statusUnavailable")}</p>
                )
              ) : tab === "skills" ? (
                skillService ? (
                  <SkillSettings service={skillService} canMutate />
                ) : (
                  <p>{t("settings.statusUnavailable")}</p>
                )
              ) : tab === "mcp" ? (
                mcpService ? (
                  <McpSettings service={mcpService} canMutate />
                ) : (
                  <p>{t("settings.statusUnavailable")}</p>
                )
              ) : tab === "workspace" ? (
                workspaceContextService ? (
                  <WorkspaceSettings
                    service={workspaceContextService}
                    canMutate
                    sessionId={activeSessionId}
                  />
                ) : (
                  <p>{t("settings.statusUnavailable")}</p>
                )
              ) : tab === "schedules" ? (
                scheduleService ? (
                  <ScheduleSettings service={scheduleService} canMutate />
                ) : (
                  <p>{t("settings.statusUnavailable")}</p>
                )
              ) : tab === "model-default" ? (
                modelDefaultService ? (
                  <ModelDefaultSettings
                    service={modelDefaultService}
                    canMutate
                  />
                ) : (
                  <p>{t("settings.statusUnavailable")}</p>
                )
              ) : (
                <p>{t("settings.capabilityHost")}</p>
              )
            }
          />
        ) : (
          mainBody
        )}
      </CoworkShell>
    </div>
  );
}
