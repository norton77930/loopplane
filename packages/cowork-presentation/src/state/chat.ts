import { failureCauseOf, type FailedCall, type FailureCause } from "../failureCause";

export type RawEvent = { type: string; payload?: unknown; occurred_at?: string };

export type TokenUsage = {
  /** Everything that was sent; the cached and cache-written tokens are parts of it (ADR 0033). */
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  /** Absent on events stored before the field existed. */
  cache_write_tokens?: number;
};

type OutputPayload = { text: string };
type ReasoningPayload = { text: string };
type ToolStartedPayload = { call_id: string; tool_name: string; input?: Record<string, unknown> };
type ToolCompletedPayload = {
  call_id: string;
  outcome: "success" | "failure";
  artifact_reference?: string | null;
  outputs?: Array<{ kind?: string; text?: string }>;
  error?: { category?: unknown; reason?: unknown } | null;
  /** What refused the call before it ran: a hook or the host's own settings. */
  denied_by?: string | null;
  /** How long the runtime says the call ran. */
  duration_seconds?: number;
};
type ApprovalPayload = {
  request_id: string;
  tool_name: string;
  call_id?: string;
  input_summary?: unknown;
  /** The input that will run, sent only when a before-tool hook changed it (ADR 0024). */
  effective_input?: Record<string, unknown> | null;
  /** Whether a `session` answer may stop the asking for file changes (ADR 0031). */
  session_grant_offered?: boolean | null;
};
/** Present only where the host can grant file changes: whether that grant is on now. */
type ApprovalResolvedPayload = { file_changes_granted?: boolean | null };
type QuestionPayload = { request_id: string; questions: Array<{ text: string; options: string[] }> };
type TurnCompletedPayload = { usage: TokenUsage };
type DiagnosticPayload = { severity: "info" | "warning" | "error"; category: string; message: string };
type TerminatedPayload = { reason: string; turns_taken: number; cause?: unknown };

/** The closed list of causes a `run-terminated` can carry (ADR 0026 D1). */
export const RUN_END_CAUSES = [
  "auth-rejected",
  "model-not-found",
  "rate-limited",
  "provider-unavailable",
  "connection-failed",
  "billing",
  "context-too-long",
  "output-limit",
  "declined",
  "prompt-blocked",
] as const;

export type RunEndCause = (typeof RUN_END_CAUSES)[number];

/**
 * A cause only the client itself can know: the desktop's local runtime stopped under the run
 * (#96). It stays out of the closed list, so no event can carry it.
 */
export type ClientEndCause = "runtime-lost";

/** A cause this client has words for; anything else is dropped, so the general text shows. */
function knownCause(value: unknown): RunEndCause | undefined {
  return RUN_END_CAUSES.find((cause) => cause === value);
}

/**
 * The runtime's messages this client has its own words for, each recognised by its category
 * and the start of its message: the rest of the message is an id or a line number.
 */
const NOTICE_KINDS = [
  { kind: "price", category: "budget", start: "model has no configured price" },
  { kind: "ledger", category: "budget", start: "the usage ledger is unavailable" },
  { kind: "input-rejected", category: "dispatcher", start: "input rejected" },
  { kind: "reply-ignored", category: "dispatcher", start: "approval decision ignored" },
  { kind: "reply-ignored", category: "dispatcher", start: "question answer ignored" },
  { kind: "record-lost", category: "checkpoint", start: "skipped a corrupt checkpoint record" },
  { kind: "call-repaired", category: "checkpoint", start: "repaired dangling tool call" },
  // The one info message shown: the model no longer sees the earlier messages in full.
  { kind: "compacted", category: "compaction", start: "compacted earlier messages" },
  // What a host's hook dispatcher reports for a hook that raised or timed out.
  { kind: "rule-skipped", category: "hooks", start: "a hook for " },
  // Any other message: a rule's reason for blocking is in the host's own words.
  { kind: "blocked", category: "hooks", start: "" },
] as const;

export type NoticeKind = (typeof NOTICE_KINDS)[number]["kind"] | "unknown";

/** A warning of the current run, or word that its earlier messages were shortened. */
export interface RunNotice {
  kind: NoticeKind;
  /** The runtime's text; only an unknown warning and a blocking rule's reason are shown. */
  message: string;
}

/**
 * A file that went with a message: its name, or what a record without a name still says of it.
 * The words for those are chosen when it is drawn, because the language can change.
 */
export type SentFile = string | { kind: "picture"; format: string } | { kind: "file" };

/** How a run read from the records ended, when it did not end well; `not-over`: it still went on then. */
export type PastEnding = "stopped" | "failed" | "limited" | "cut-off" | "not-over";

/**
 * An earlier conversation was opened again for a message: `opening` while the server has not
 * answered, then when that was (ms) and what answers now. `model` null is the server's own default,
 * which has no name here; `before` is given only when another model answered until then. `start`: it
 * is the first message of a branch, which was never open before.
 */
export type Reopened = "opening" | { at: number; model: string | null; before?: string; start?: true };

export type ConversationEntry =
  /**
   * `files`: what went with the message, when anything did. `at`: when it was said (ms since the
   * epoch), in a conversation read from its records and in what is added to it later.
   * `over`: its run ended without a line that says so, or never started.
   * `reopened`: the conversation was opened again for it.
   * `position`: the number of its record, when it was read from the records.
   */
  | { kind: "user"; text: string; files?: readonly SentFile[]; at?: number; over?: true; reopened?: Reopened; position?: number }
  | { kind: "reasoning"; text: string }
  | { kind: "assistant"; text: string; position?: number }
  | {
      kind: "tool";
      callId: string;
      name: string;
      outcome?: "success" | "failure";
      artifactReference?: string;
      /**
       * What the call was given, as the started event carried it, or as a before-tool
       * hook changed it when the call asked for approval.
       */
      input?: Record<string, unknown>;
      /** The text the call returned, or the reason it failed when it returned none. */
      result?: string;
      /**
       * The user denied the approval request for this call. The runtime reports a
       * denial as an ordinary failure, so this is recorded from the decision the
       * client itself sent.
       */
      denied?: true;
      /**
       * The call was refused because its path resolves outside the working scope,
       * not because the tool broke. See `isScopeRefusal`.
       */
      outOfScope?: true;
      /** Why the call failed, when this client has words for it. */
      failure?: FailureCause;
      /** What the user answered when this call asked a question. */
      answer?: string[];
      /** An approval request that spoke of the file-change grant was made for this call. */
      askedFirst?: true;
      /** A file change made without asking, because the grant was on (ADR 0031 D7). */
      notAsked?: true;
    }
  | {
      kind: "terminated";
      reason: string;
      /** Absent while the client knows the run ended but not how many turns it took. */
      turns?: number;
      /**
       * Set when the client inferred the ending instead of receiving `run-terminated`
       * on the stream: from its own confirmed Stop, or from the submit's outcome.
       * A later `run-terminated` for the same run replaces such a line.
       */
      source?: "stop" | "outcome";
      /** The user's own Stop ended the run. */
      byUser?: true;
      /** Why it ended, when the reason does not say it all (ADR 0026). */
      cause?: RunEndCause | ClientEndCause;
    }
  /**
   * A run read from the records that did not end well, said in the transcript. Never a
   * `terminated` line: that one belongs to a run this client watched, and waits for the stream.
   */
  | { kind: "past-ending"; ending: PastEnding; replied: boolean };

/**
 * When things happened, on this client's own clock: the time a frame arrived, never a
 * server timestamp, so a client whose clock is off still shows true elapsed times. Kept
 * beside the entries, not in them, so the entries stay exactly what the events carry. A
 * conversation reopened from its record has none of this, and shows no elapsed time.
 */
export interface RunTiming {
  /** When the person sent the message that started the run (ms since the epoch). */
  runStartedAt?: number;
  /** When the run ended; absent while it runs. */
  runEndedAt?: number;
  /** Per tool call: when it started and, once finished, how long it ran. */
  calls: Record<string, { startedAt: number; durationMs?: number }>;
}

export interface UsageState {
  last?: TokenUsage;
  total: TokenUsage;
}

export interface ChatState {
  entries: ConversationEntry[];
  pendingApproval?: {
    requestId: string;
    toolName: string;
    callId?: string;
    /** When the request arrived (ms). */
    askedAt?: number;
    /**
     * The tool input for the dialog to list: the input a before-tool hook changed it to,
     * else the whole input the call started with when the client has it, else the approval
     * event's one-line summary (which the runtime cuts).
     */
    inputSummary?: unknown;
    /** Absent when the runtime says nothing of the grant: no choice is offered then. */
    sessionGrantOffered?: boolean;
  };
  pendingQuestion?: {
    requestId: string;
    prompt: string;
    options: string[];
    /** The tool that was running when it asked; the question event names no call. */
    callId?: string;
  };
  usage: UsageState;
  status: "idle" | "running" | "terminated" | "error";
  timing?: RunTiming;
  /** The current run's warnings, one of each; absent when there are none. */
  notices?: RunNotice[];
  /**
   * Whether file changes go through without asking, as the runtime last said it. Absent
   * until it says; never worked out here (ADR 0031 D7).
   */
  fileChangesGranted?: boolean;
}

export const ZERO_USAGE: TokenUsage = {
  input_tokens: 0,
  output_tokens: 0,
  cached_tokens: 0,
  reasoning_tokens: 0,
  cache_write_tokens: 0,
};

export const initialState: ChatState = {
  entries: [],
  usage: { total: ZERO_USAGE },
  status: "idle",
};

const NO_TIMING: RunTiming = { calls: {} };

function withTiming(state: ChatState, change: (timing: RunTiming) => RunTiming): ChatState {
  return { ...state, timing: change(state.timing ?? NO_TIMING) };
}

/** Whether the messages say when they were said: the conversation was read from its records. */
export function isTimed(entries: readonly ConversationEntry[]): boolean {
  return entries.some((entry) => entry.kind === "user" && entry.at !== undefined);
}

const lastMessage = (entries: readonly ConversationEntry[]): number => entries.map((entry) => entry.kind).lastIndexOf("user");

/**
 * Whether the run of the last message still goes, by what is shown. `status` cannot say it: it
 * also changes with the connection, while the run goes on.
 */
export function lastRunOpen({ entries }: Pick<ChatState, "entries">): boolean {
  const start = lastMessage(entries);
  const message = entries[start];
  return (
    message?.kind === "user" &&
    !message.over &&
    !entries.slice(start).some((entry) => entry.kind === "past-ending" || entry.kind === "terminated")
  );
}

/** Close the last run when it is known to be over and nothing in the transcript says so. */
export function lastRunOver<T extends Pick<ChatState, "entries">>(state: T): T {
  if (!lastRunOpen(state)) return state;
  const start = lastMessage(state.entries);
  return {
    ...state,
    entries: state.entries.map((entry, index) => (index === start && entry.kind === "user" ? { ...entry, over: true as const } : entry)),
  };
}

/** `now` is the time the message was sent; tests pass their own. */
export function userPrompt(state: ChatState, text: string, now: number = Date.now(), files?: readonly SentFile[], reopened?: Reopened): ChatState {
  const { runEndedAt: _ended, ...earlier } = state.timing ?? NO_TIMING;
  const { notices: _notices, ...kept } = state;
  // Where the earlier messages say when they were said, a new one does too.
  const timed = isTimed(state.entries);
  return {
    ...kept,
    entries: [
      ...state.entries,
      { kind: "user", text, ...(files?.length ? { files } : {}), ...(timed ? { at: now } : {}), ...(reopened ? { reopened } : {}) },
    ],
    status: "running",
    timing: { ...earlier, runStartedAt: now },
  };
}

export function errored(state: ChatState): ChatState {
  return { ...state, status: "error" };
}

/** How a run ended, when the client learns it some other way than `run-terminated`. */
export interface RunSettlement {
  reason: string;
  turns?: number;
  source: "stop" | "outcome";
  byUser?: boolean;
  cause?: ClientEndCause;
  /** When the client learned it (ms since the epoch); the time of the call when absent. */
  at?: number;
}

/**
 * Close a running run whose terminal event never reached the stream: the host
 * confirmed the user's Stop, or the submit answered with the run's outcome. It
 * applies only while the run is still shown as running, so a run the stream
 * already ended, or a connection error the user is retrying, is left as it is.
 * A second settlement for the same run only fills in a turn count still missing.
 */
export function runSettled(state: ChatState, settlement: RunSettlement): ChatState {
  if (state.status !== "running") {
    const inferred = inferredEnding(state);
    if (inferred && inferred.turns === undefined && settlement.turns !== undefined && inferred.reason === settlement.reason) {
      return { ...state, entries: [...state.entries.slice(0, -1), { ...inferred, turns: settlement.turns }] };
    }
    return state;
  }
  return withTiming(
    {
      ...state,
      status: "terminated",
      pendingApproval: undefined,
      pendingQuestion: undefined,
      entries: [
        ...state.entries,
        {
          kind: "terminated",
          reason: settlement.reason,
          ...(settlement.turns !== undefined ? { turns: settlement.turns } : {}),
          source: settlement.source,
          ...(settlement.byUser ? { byUser: true as const } : {}),
          ...(settlement.cause ? { cause: settlement.cause } : {}),
        },
      ],
    },
    (timing) => ({ ...timing, runEndedAt: settlement.at ?? Date.now() }),
  );
}

/** The run-ended line the client inferred for the run just shown, if it is the last entry. */
function inferredEnding(state: ChatState): Extract<ConversationEntry, { kind: "terminated" }> | undefined {
  if (state.status !== "terminated") return undefined;
  const last = state.entries[state.entries.length - 1];
  return last?.kind === "terminated" && last.source ? last : undefined;
}

/**
 * The oldest run-ended line the client inferred that the stream has not confirmed yet, or -1.
 * The submit can answer before the stream has delivered the run's frames, so until the
 * stream's own `run-terminated` arrives, what it delivers belongs to that run: before the line.
 */
function unconfirmedEnding(entries: ConversationEntry[]): number {
  return entries.findIndex((entry) => entry.kind === "terminated" && entry.source !== undefined);
}

/** Add the stream's output to the run it belongs to: before that run's inferred line, if any. */
function placeOutput(state: ChatState, add: (entries: ConversationEntry[]) => ConversationEntry[]): ChatState {
  const at = unconfirmedEnding(state.entries);
  if (at < 0) return { ...state, entries: add(state.entries) };
  return { ...state, entries: [...add(state.entries.slice(0, at)), ...state.entries.slice(at)] };
}

/**
 * A newly opened stream carries only what happens from now on, so the endings inferred
 * before it are final: none of them waits for its `run-terminated` any more.
 */
export function streamOpened(state: ChatState): ChatState {
  if (unconfirmedEnding(state.entries) < 0) return state;
  return {
    ...state,
    entries: state.entries.map((entry) => {
      if (entry.kind !== "terminated" || entry.source === undefined) return entry;
      const { source: _source, ...ended } = entry;
      return ended;
    }),
  };
}

/** `now` is the time the frame arrived; tests pass their own. */
export function reduce(state: ChatState, event: RawEvent, now: number = Date.now()): ChatState {
  switch (event.type) {
    case "assistant-output-increment":
      return placeOutput(state, (entries) => appendText(entries, "assistant", (event.payload as OutputPayload).text));
    case "assistant-reasoning-increment":
      return placeOutput(state, (entries) => appendText(entries, "reasoning", (event.payload as ReasoningPayload).text));
    case "tool-call-started": {
      const payload = event.payload as ToolStartedPayload;
      return withTiming(
        placeOutput(state, (entries) => [
          ...entries,
          {
            kind: "tool",
            callId: payload.call_id,
            name: payload.tool_name,
            ...(payload.input ? { input: payload.input } : {}),
            // An approval request that follows takes the mark off again.
            ...(state.fileChangesGranted && FILE_CHANGE_TOOLS.has(payload.tool_name) ? { notAsked: true as const } : {}),
          },
        ]),
        (timing) => ({ ...timing, calls: { ...timing.calls, [payload.call_id]: { startedAt: now } } }),
      );
    }
    case "tool-call-completed": {
      const payload = event.payload as ToolCompletedPayload;
      return withTiming({
        ...state,
        entries: state.entries.map((entry) =>
          entry.kind === "tool" && entry.callId === payload.call_id && entry.outcome === undefined
            ? {
                ...entry,
                outcome: payload.outcome,
                ...(payload.artifact_reference ? { artifactReference: payload.artifact_reference } : {}),
                ...resultOf(payload),
                ...(isScopeRefusal(payload) ? { outOfScope: true as const } : {}),
                ...failureOf(payload, entry.name),
              }
            : entry,
        ),
      }, (timing) => {
        const call = timing.calls[payload.call_id];
        if (!call || call.durationMs !== undefined) return timing;
        const reported = payload.duration_seconds;
        const durationMs = typeof reported === "number" && Number.isFinite(reported) && reported >= 0
          ? Math.round(reported * 1000)
          : Math.max(0, now - call.startedAt);
        return { ...timing, calls: { ...timing.calls, [payload.call_id]: { ...call, durationMs } } };
      });
    }
    case "approval-requested": {
      const payload = event.payload as ApprovalPayload;
      const callId = payload.call_id ?? lastToolCall(state, (entry) => entry.name === payload.tool_name);
      // The runtime's one-line summary is cut at a fixed length, so a long input arrives
      // short. The call's own started event carried the whole input: prefer it. That event
      // comes before the before-tool hook, so an input the hook changed wins over it.
      const changedInput = isInput(payload.effective_input) ? payload.effective_input : undefined;
      const startedInput = callId ? toolInputOf(state, callId) : undefined;
      const summary = changedInput ?? startedInput ?? payload.input_summary;
      const offered = payload.session_grant_offered;
      const inputs = changedInput && callId ? withToolInput(state.entries, callId, changedInput) : state.entries;
      return {
        ...state,
        entries: callId ? withAsked(inputs, callId, typeof offered === "boolean") : inputs,
        pendingApproval: {
          requestId: payload.request_id,
          toolName: payload.tool_name,
          // The same request sent again (a reconnect) has waited since the first time.
          askedAt: state.pendingApproval?.requestId === payload.request_id ? (state.pendingApproval?.askedAt ?? now) : now,
          ...(callId ? { callId } : {}),
          ...(summary !== undefined && summary !== "" ? { inputSummary: summary } : {}),
          ...(typeof offered === "boolean" ? { sessionGrantOffered: offered } : {}),
        },
      };
    }
    case "approval-resolved": {
      const granted = (event.payload as ApprovalResolvedPayload).file_changes_granted;
      return typeof granted === "boolean" ? fileChangeGrantChanged(state, granted) : state;
    }
    case "question-asked": {
      const payload = event.payload as QuestionPayload;
      const question = payload.questions[0];
      const askingCall = lastToolCall(state, (entry) => entry.outcome === undefined);
      return {
        ...state,
        pendingQuestion: {
          requestId: payload.request_id,
          prompt: question?.text ?? "",
          options: question?.options ?? [],
          ...(askingCall ? { callId: askingCall } : {}),
        },
      };
    }
    case "turn-completed": {
      const payload = event.payload as TurnCompletedPayload;
      return { ...state, usage: { last: payload.usage, total: sumUsage(state.usage.total, payload.usage) } };
    }
    case "diagnostic":
      return withNotice(state, event.payload as DiagnosticPayload);
    case "run-terminated": {
      const payload = event.payload as TerminatedPayload;
      const cause = knownCause(payload.cause);
      const ended: ConversationEntry = {
        kind: "terminated",
        reason: payload.reason,
        turns: payload.turns_taken,
        ...(cause ? { cause } : {}),
      };
      const at = unconfirmedEnding(state.entries);
      if (at >= 0) {
        // The stream's own word on a run the client already closed: replace, never repeat.
        // A newer run may already be under way after it; its status is left alone.
        const inferred = state.entries[at] as Extract<ConversationEntry, { kind: "terminated" }>;
        const byUser = inferred.byUser && payload.reason === "cancelled";
        return {
          ...state,
          entries: [
            ...state.entries.slice(0, at),
            byUser ? { ...ended, byUser: true } : ended,
            ...state.entries.slice(at + 1),
          ],
        };
      }
      return withTiming(
        {
          ...state,
          status: "terminated",
          pendingApproval: undefined,
          pendingQuestion: undefined,
          entries: [...state.entries, ended],
        },
        (timing) => ({ ...timing, runEndedAt: now }),
      );
    }
    default:
      return state;
  }
}

const FILE_CHANGE_TOOLS = new Set(["write_file", "edit_file"]);

/**
 * The grant is on, or off, from now: what the runtime said in `approval-resolved` or in the
 * reply to a take-back, or what a host knows when the conversation it belongs to is gone.
 */
export function fileChangeGrantChanged(state: ChatState, granted: boolean): ChatState {
  if ((state.fileChangesGranted ?? false) === granted) return state;
  if (!granted) return { ...state, fileChangesGranted: false };
  // A call that had started and was not asked about goes through under the grant just given.
  return {
    ...state,
    fileChangesGranted: true,
    entries: state.entries.map((entry) =>
      entry.kind === "tool" && entry.outcome === undefined && !entry.askedFirst && FILE_CHANGE_TOOLS.has(entry.name)
        ? { ...entry, notAsked: true as const }
        : entry,
    ),
  };
}

/** `entries` with the latest row of this call marked as asked about. */
function withAsked(entries: ConversationEntry[], callId: string, spokeOfGrant: boolean): ConversationEntry[] {
  for (let index = entries.length - 1; index >= 0; index--) {
    const entry = entries[index];
    if (entry?.kind !== "tool" || entry.callId !== callId) continue;
    if (!spokeOfGrant && !entry.notAsked) return entries;
    const { notAsked: _notAsked, ...row } = entry;
    const asked = spokeOfGrant ? { ...row, askedFirst: true as const } : row;
    return [...entries.slice(0, index), asked, ...entries.slice(index + 1)];
  }
  return entries;
}

/** `state` with this warning added, unless it is not one for the person or is already there. */
function withNotice(state: ChatState, { severity, category, message }: DiagnosticPayload): ChatState {
  // A gateway warning names no call, and the tool's own card already says it.
  if (category === "gateway") return state;
  const known = NOTICE_KINDS.find((each) => each.category === category && message.startsWith(each.start));
  const kind: NoticeKind = known?.kind ?? "unknown";
  if (severity === "info" && kind !== "compacted") return state;
  if (kind === "blocked" && !message.trim()) return state;
  // A kind with fixed words is one notice; one shown in the runtime's words, one per message.
  const byMessage = kind === "blocked" || kind === "unknown";
  const notices = state.notices ?? [];
  if (notices.some((notice) => notice.kind === kind && (!byMessage || notice.message === message))) return state;
  return { ...state, notices: [...notices, { kind, message }] };
}

/**
 * The runtime's one fixed refusal for a path outside the working scope
 * (`loopplane.tools.internal._OUTSIDE_SCOPE`; contracts/workspace-tools.md of 095).
 */
const OUT_OF_SCOPE_REASON = "path resolves outside the working scope";

/**
 * Whether a completed call was refused by the working scope. The event carries no
 * dedicated field for it: the runtime reports the refusal as a `validation`
 * failure, the same category as an ordinary failed read or write, so the fixed
 * reason sentence is the only thing that tells the two apart. This is the one
 * place that matches it.
 */
export function isScopeRefusal(payload: ToolCompletedPayload): boolean {
  return (
    payload.outcome === "failure" &&
    payload.error?.category === "validation" &&
    payload.error?.reason === OUT_OF_SCOPE_REASON
  );
}

export function failureOf(call: FailedCall, toolName: string): { failure?: FailureCause } {
  const failure = failureCauseOf(call, toolName);
  return failure === undefined ? {} : { failure };
}

/** The text a completed call returned, or the reason it failed. */
export function resultOf(payload: ToolCompletedPayload): { result?: string } {
  const texts = (payload.outputs ?? []).flatMap((block) =>
    block.kind === "text" && typeof block.text === "string" && block.text ? [block.text] : [],
  );
  if (texts.length > 0) return { result: texts.join("\n") };
  const reason = payload.error?.reason;
  return typeof reason === "string" && reason ? { result: reason } : {};
}

/**
 * Clear the approval prompt after the user chose. A denial is remembered on the
 * tool row: the runtime reports it as a plain failure, and the row has to say
 * "you denied this" without being opened.
 */
export function approvalDecided(state: ChatState, decision: { allow: boolean }, decidedCallId?: string): ChatState {
  // The server's events can overtake the answer to the decision request, and the run's
  // end clears the prompt. The caller therefore passes the call the prompt was for, so
  // the decision is still recorded when the prompt is already gone.
  const callId = decidedCallId ?? state.pendingApproval?.callId;
  const cleared = state.pendingApproval ? { ...state, pendingApproval: undefined } : state;
  if (decision.allow || callId === undefined) return cleared;
  return {
    ...cleared,
    // The runtime may already have reported the failure by the time the decision is
    // recorded, so the row is found by its call, whatever its outcome.
    entries: cleared.entries.map((entry) =>
      entry.kind === "tool" && entry.callId === callId ? { ...entry, denied: true as const } : entry,
    ),
  };
}

/**
 * Clear the question prompt after the user answered and keep the answer on the
 * tool row that asked (the call that was running when the question arrived).
 */
export function questionAnswered(state: ChatState, answers: string[], askingCallId?: string): ChatState {
  // As with approvals: the run can end, and clear the prompt, before the answer is recorded.
  const callId = askingCallId ?? state.pendingQuestion?.callId;
  const cleared = state.pendingQuestion ? { ...state, pendingQuestion: undefined } : state;
  if (callId === undefined) return cleared;
  return {
    ...cleared,
    entries: cleared.entries.map((entry) =>
      entry.kind === "tool" && entry.callId === callId ? { ...entry, answer: answers } : entry,
    ),
  };
}

/** The call id of the most recent tool row matching `test`. */
function toolInputOf(state: ChatState, callId: string): Record<string, unknown> | undefined {
  for (let index = state.entries.length - 1; index >= 0; index--) {
    const entry = state.entries[index];
    if (entry?.kind === "tool" && entry.callId === callId) {
      return entry.input && Object.keys(entry.input).length > 0 ? entry.input : undefined;
    }
  }
  return undefined;
}

function isInput(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `entries` with the input of the latest tool row of this call replaced. */
function withToolInput(entries: ConversationEntry[], callId: string, input: Record<string, unknown>): ConversationEntry[] {
  for (let index = entries.length - 1; index >= 0; index--) {
    const entry = entries[index];
    if (entry?.kind === "tool" && entry.callId === callId) {
      return [...entries.slice(0, index), { ...entry, input }, ...entries.slice(index + 1)];
    }
  }
  return entries;
}

function lastToolCall(
  state: ChatState,
  test: (entry: Extract<ConversationEntry, { kind: "tool" }>) => boolean,
): string | undefined {
  for (let index = state.entries.length - 1; index >= 0; index--) {
    const entry = state.entries[index];
    if (entry?.kind === "tool" && test(entry)) return entry.callId;
  }
  return undefined;
}

function appendText(entries: ConversationEntry[], kind: "assistant" | "reasoning", text: string): ConversationEntry[] {
  const last = entries[entries.length - 1];
  return last?.kind === kind
    ? [...entries.slice(0, -1), { kind, text: last.text + text }]
    : [...entries, { kind, text }];
}

function sumUsage(a: TokenUsage, b: TokenUsage): TokenUsage {
  return {
    input_tokens: a.input_tokens + b.input_tokens,
    output_tokens: a.output_tokens + b.output_tokens,
    cached_tokens: a.cached_tokens + b.cached_tokens,
    reasoning_tokens: a.reasoning_tokens + b.reasoning_tokens,
    cache_write_tokens: (a.cache_write_tokens ?? 0) + (b.cache_write_tokens ?? 0),
  };
}
