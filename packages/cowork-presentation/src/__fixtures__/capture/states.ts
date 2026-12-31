// The capture states for the redesign's `visual` gates (issue #72), shared by the
// web and desktop capture entries. Each state says which surfaces draw it, the run
// the scripted host plays once the fixture prompt is sent, and any steps after it.
//
// To add a state: add one entry to CAPTURE_STATES (and its text to ../redesign.ts
// when the fixture has none yet), then `npm run capture -- --view <name>`.

import type { RawEvent } from "../../state/chat";
import { ADVANCE, advanceClock } from "./clock";
import { BRANCH_MESSAGE, NEXT_MESSAGE, NEXT_REPLY, OLD_CONVERSATION_TITLE } from "../oldConversation";
import type { FixtureLocale, RedesignFixture } from "../redesign";

export type CaptureSurface = "desktop" | "web";
export type CaptureTheme = "light" | "dark";

/** What the scripted host plays after the prompt is sent. */
export interface CaptureRun {
  prompt: string;
  /** The open conversation's title when it is not the fixture's first one (a conversation about other things). */
  title?: string;
  events: RawEvent[];
  /** What the run does once the waiting approval or question is answered. */
  afterAnswer?: RawEvent[];
  /** Finished turns sent before this one, so the conversation has something to scroll back to. */
  earlier?: { prompt: string; events: RawEvent[] }[];
  /** What arrives while the run waits, when the capture script asks for it (`window.captureLater()`). */
  later?: RawEvent[];
  /** How the run ends. Absent while it is still going: a running tool, a waiting approval. */
  end?: { reason: string; turns: number; cause?: string };
}

/** Accessible names of a control, per surface and language. */
export type ControlName = Partial<Record<CaptureSurface, Record<FixtureLocale, string>>>;

export interface CaptureDriver {
  surface: CaptureSurface;
  lang: FixtureLocale;
  fix: RedesignFixture;
  /** Click the button whose accessible name or text is this control's name. */
  click(name: ControlName): Promise<void>;
  /** Click the element the selector names, for a control that is not a button (a checkbox). */
  press(selector: string): Promise<void>;
  /** Scroll the element to its top, as a person reading earlier text does. */
  scrollToTop(selector: string): Promise<void>;
  /** Click it only when it reports itself expanded (`aria-expanded="true"`): a panel that is open is closed, one that is closed is left. */
  clickIfExpanded(name: ControlName): Promise<void>;
  /** Type a value into the field the selector names, as a person would, without sending it anywhere. */
  fill(selector: string, value: string): Promise<void>;
  /** Type the message into the composer and press Send, with the clock held from then on. */
  send(prompt: string): Promise<void>;
  /** Open the conversation with this title from the list, which a narrow window keeps closed. */
  openConversation(title: string): Promise<void>;
  /** Let pending renders and timers settle. */
  settle(ms?: number): Promise<void>;
}

/** `never`: it has not answered yet. The refusals are the host's own words. */
export type CaptureReopening =
  | { answer: "never" | "a run is already active" | "the conversation is still ending" }
  | { answer: "opened"; model?: string; cost: string; events: (lang: FixtureLocale) => RawEvent[] };

export interface CaptureFork {
  /** The server's reason for making no branch. */
  refused?: string;
  /** The conversation is deleted once it was forked. */
  originDeleted?: true;
  /** The reply to the first message in the branch is still being written. */
  replying?: true;
  /** The conversation's last run was cut off. */
  cutOff?: true;
  longTitle?: true;
}

export interface CaptureState {
  view: string;
  surfaces: CaptureSurface[];
  /** Shown before signing in (web login). */
  signedOut?: boolean;
  run?: (fix: RedesignFixture) => CaptureRun;
  /** The desktop has no folder bound (the host lists none), as on a first launch. */
  unbound?: true;
  /** An earlier conversation of the list, and what the scripted host answers when it is read. */
  old?: "messages" | "refused" | "loading" | "failed" | "empty";
  /** What the scripted host does when a message opens the earlier conversation again. */
  reopen?: CaptureReopening;
  /** What Fork makes of the earlier conversation. */
  fork?: CaptureFork;
  /** Steps after the run has played, such as opening a panel. */
  then?: (driver: CaptureDriver) => Promise<void>;
}

// ---- Events built from the fixture conversation ----------------------------

const text = (value: string): RawEvent => ({ type: "assistant-output-increment", payload: { text: value } });

const toolInputs = (fix: RedesignFixture): Record<string, unknown>[] => {
  const [grep, read, run] = fix.current.tools;
  const [pattern, path] = grep!.target.split(/\s{2,}\S+\s{2,}/);
  // The command names its limit, as a host that sets one for its commands would send it.
  return [{ pattern, path }, { path: read.target }, { command: run!.target, timeout_seconds: run!.limitMs! / 1000 }];
};

const started = (fix: RedesignFixture, index: number): RawEvent => ({
  type: "tool-call-started",
  payload: { call_id: `call-${index + 1}`, tool_name: fix.current.tools[index]!.name, input: toolInputs(fix)[index] },
});

/** Time passes in the scripted run: the held clock moves on (see ./clock). */
const advance = (ms: number): RawEvent => ({ type: ADVANCE, payload: { ms } });

/** What each tool returns, in the form the runtime writes it, so the one-line result is read from it. */
function toolOutput(fix: RedesignFixture, index: number): string {
  const read = fix.current.tools[1]!;
  switch (index) {
    case 0:
      return [
        `${read.target}:88: os.replace(tmp, target)`,
        `${read.target}:131: os.replace(staged, final)`,
        `tests/desktop/test_restore.py:42: monkeypatch.setattr(os, "replace", flaky_replace)`,
      ].join("\n");
    case 1:
      return Array.from({ length: 212 }, (_, line) => `# ${read.target} line ${line + 1}`).join("\n");
    default:
      return ["collecting ... collected 200 items", "tests/desktop/test_restore.py ........F", fix.labels.testResult].join("\n");
  }
}

const completed = (
  fix: RedesignFixture,
  index: number,
  seconds: number,
  outcome: "success" | "failure" = "success",
  output = toolOutput(fix, index),
): RawEvent => ({
  type: "tool-call-completed",
  payload: { call_id: `call-${index + 1}`, outcome, duration_seconds: seconds, outputs: [{ kind: "text", text: output }] },
});

/** A call that failed, or was refused, with what the runtime says of it. */
const failedCall = (n: number, tool: string, input: unknown, category: string, reason: string, deniedBy: string | null = null): RawEvent[] => [
  { type: "tool-call-started", payload: { call_id: `failed-${n}`, tool_name: tool, input } },
  advance(300),
  {
    type: "tool-call-completed",
    payload: { call_id: `failed-${n}`, outcome: "failure", duration_seconds: 0.3, outputs: [], error: { category, reason }, denied_by: deniedBy },
  },
];

/** The two finished look-ups every run in the fixture starts with: about two seconds of work. */
const lookups = (fix: RedesignFixture): RawEvent[] => [
  advance(600),
  started(fix, 0),
  advance(fix.current.tools[0]!.ms),
  completed(fix, 0, fix.current.tools[0]!.ms / 1000),
  advance(400),
  started(fix, 1),
  advance(fix.current.tools[1]!.ms),
  completed(fix, 1, fix.current.tools[1]!.ms / 1000),
  advance(40),
];

const usage = (input: number, output: number): RawEvent => ({
  type: "turn-completed",
  payload: { usage: { input_tokens: input, output_tokens: output, cached_tokens: 0, reasoning_tokens: 0 } },
});

/** The streaming reply cut where the prototype cuts it (62 %), with code spans kept closed. */
function partialReply(reply: string): string {
  let cut = reply.slice(0, Math.floor(reply.length * 0.62));
  if ((cut.match(/`/g) ?? []).length % 2) cut += "`";
  return cut;
}

const conversation = (fix: RedesignFixture, events: RawEvent[], end?: CaptureRun["end"]): CaptureRun => ({
  prompt: fix.current.user,
  events,
  ...(end ? { end } : {}),
});

/** The test run ends after `seconds` (the prototype's runs take 31 s, the approval's 52 s). */
const finishedTest = (fix: RedesignFixture, seconds = 31.2): RawEvent[] => [
  started(fix, 2),
  advance(seconds * 1000),
  completed(fix, 2, seconds),
];

/** The test run going for 47 s of its 120 s, as the prototype's running tool shows it. */
const runningTest = (fix: RedesignFixture): RawEvent[] => [started(fix, 2), advance(47_000)];

/** A runtime warning (issue #46), in the runtime's own words. */
const warning = (category: string, message: string): RawEvent => ({
  type: "diagnostic",
  payload: { severity: "warning", category, message },
});
/** Both are sent on every turn they apply to, so the runs below repeat them. */
const NO_PRICE = warning("budget", "model has no configured price; the USD budget cap is not enforced for this turn");
const NO_LEDGER = warning("budget", "the usage ledger is unavailable; the per-user monthly cap is not enforced for this turn");
/** The runtime sends one per compaction; the counts differ and are not shown. */
const COMPACTED: RawEvent = {
  type: "diagnostic",
  payload: { severity: "info", category: "compaction", message: "compacted earlier messages: 21 messages became 5" },
};

/** Finished reads of further files, enough to make the timeline scroll. */
const moreReads = (count: number): RawEvent[] =>
  Array.from({ length: count }, (_, index) => index + 4).flatMap((n): RawEvent[] => [
    { type: "tool-call-started", payload: { call_id: `call-${n}`, tool_name: "read_file", input: { path: `src/part_${n}.py` } } },
    advance(300),
    {
      type: "tool-call-completed",
      payload: { call_id: `call-${n}`, outcome: "success", duration_seconds: 0.3, outputs: [{ kind: "text", text: "ok" }] },
    },
    NO_PRICE,
  ]);

// ---- The states ------------------------------------------------------------

const BOTH: CaptureSurface[] = ["desktop", "web"];

const SETTINGS: ControlName = {
  desktop: { en: "Settings", "zh-TW": "設定" },
  web: { en: "Settings", "zh-TW": "設定" },
};
/** A section's name in the settings list; `surfaces` leaves out the window that does not list it. */
const section = (en: string, zh: string, surfaces: CaptureSurface[] = BOTH): ControlName =>
  Object.fromEntries(surfaces.map((surface) => [surface, { en, "zh-TW": zh }]));
const PROVIDER_SECTION = section("Model provider", "模型供應商", ["desktop"]);
const SETTINGS_SECTIONS: Array<{ view: string; name: ControlName; surfaces: CaptureSurface[] }> = [
  { view: "settings-capabilities", name: section("Capabilities", "功能", ["desktop"]), surfaces: ["desktop"] },
  { view: "settings-agent-controls", name: section("Agent controls", "代理控制"), surfaces: BOTH },
  { view: "settings-memory", name: section("Memory", "記憶"), surfaces: BOTH },
  { view: "settings-skills", name: section("Skills", "技能"), surfaces: BOTH },
  { view: "settings-mcp", name: section("MCP", "MCP"), surfaces: BOTH },
  { view: "settings-workspace", name: section("Folder", "資料夾"), surfaces: BOTH },
  { view: "settings-schedules", name: section("Schedules", "排程"), surfaces: BOTH },
  { view: "settings-model-default", name: section("Model default", "預設模型"), surfaces: BOTH },
];
const CONVERSATIONS: ControlName = {
  desktop: { en: "Conversations", "zh-TW": "對話" },
  web: { en: "Conversations", "zh-TW": "對話" },
};
const STOP: ControlName = { web: { en: "Stop", "zh-TW": "停止" } };
const ACTIVITY: ControlName = {
  desktop: { en: "Activity", "zh-TW": "活動" },
  web: { en: "Activity", "zh-TW": "活動" },
};
const INSPECTION: ControlName = {
  desktop: { en: "Inspection", "zh-TW": "檢視" },
  web: { en: "Inspection", "zh-TW": "檢視" },
};

/**
 * The approval asks about an edit: the prototype's diff has a removed line, which only an edit
 * can carry (a write is all added lines). The fixture names `write_file`; the edit tool is the
 * one whose input holds both sides of the change.
 */
const EDIT_TOOL = "edit_file";

/** The two sides of a diff written as "- removed" and "+ added" lines. */
function editOf(diff: readonly string[]): { old_string: string; new_string: string } {
  const side = (sign: string) =>
    diff
      .filter((line) => line.startsWith(sign))
      .map((line) => line.slice(2))
      .join("\n");
  return { old_string: side("-"), new_string: side("+") };
}

/** An edit of `file` waiting for the person. */
const approvalRun = (fix: RedesignFixture, file: string): CaptureRun => ({
  afterAnswer: [text(fix.current.replyDone)],
  ...conversation(fix, [
    text(fix.current.replyStart + "\n\n"),
    ...lookups(fix),
    ...finishedTest(fix, 52),
    advance(2_000),
    text(fix.current.replyMore + "\n\n"),
    {
      type: "tool-call-started",
      payload: { call_id: "call-4", tool_name: EDIT_TOOL, input: { path: file, ...editOf(fix.current.approval.diff) } },
    },
    {
      type: "approval-requested",
      payload: { request_id: "approval-1", tool_name: EDIT_TOOL, call_id: "call-4", input_summary: file },
    },
  ]),
});

// ---- The file-change grant (ADR 0031), desktop only ------------------------

/** One edit of `file` asking for approval, saying whether a `session` answer may give the grant. */
const editAsking = (callId: string, file: string, change: { old_string: string; new_string: string }, offered: boolean): RawEvent[] => [
  { type: "tool-call-started", payload: { call_id: callId, tool_name: EDIT_TOOL, input: { path: file, ...change } } },
  {
    type: "approval-requested",
    payload: { request_id: `approval-${callId}`, tool_name: EDIT_TOOL, call_id: callId, input_summary: file, session_grant_offered: offered },
  },
];

/** A finished edit that ran without asking. */
const edited = (callId: string, path: string): RawEvent[] => [
  { type: "tool-call-started", payload: { call_id: callId, tool_name: EDIT_TOOL, input: { path, old_string: "a", new_string: "b" } } },
  advance(300),
  {
    type: "tool-call-completed",
    payload: { call_id: callId, outcome: "success", duration_seconds: 0.3, outputs: [{ kind: "text", text: "ok" }] },
  },
];

/** The approval of `approvalRun`, offering to stop asking. */
const offeringRun = (fix: RedesignFixture): CaptureRun => {
  const run = approvalRun(fix, fix.current.approval.file);
  return {
    ...run,
    events: run.events.map((event) =>
      event.type === "approval-requested" ? { ...event, payload: { ...(event.payload as object), session_grant_offered: true } } : event,
    ),
  };
};

/**
 * The person ticks the box on a first edit and allows it; `next` is what the run does under
 * the grant. The first edit asked, so only what follows is marked.
 */
const grantedRun = (fix: RedesignFixture, next: RawEvent[]): CaptureRun => ({
  ...conversation(fix, [
    text(fix.current.replyStart + "\n\n"),
    ...lookups(fix),
    advance(2_000),
    ...editAsking("call-10", "apps/desktop/sidecar/bridge.py", editOf(fix.current.approval.diff), true),
  ]),
  afterAnswer: [
    { type: "approval-resolved", payload: { request_id: "approval-call-10", decision: "allow", scope: "session", file_changes_granted: true } },
    advance(300),
    { type: "tool-call-completed", payload: { call_id: "call-10", outcome: "success", duration_seconds: 0.3, outputs: [{ kind: "text", text: "ok" }] } },
    ...next,
  ],
});

const STOP_ASKING = ".dock-session-grant input";
const ALLOW_AND_STOP: ControlName = { desktop: { en: "Allow, and stop asking", "zh-TW": "允許，之後不再問" } };

const giveTheGrant = async (driver: CaptureDriver): Promise<void> => {
  await driver.press(STOP_ASKING);
  await driver.click(ALLOW_AND_STOP);
  // The run plays on after the answer, one event at a time.
  await driver.settle(800);
};

/** The agent asks and the run waits for the answer. */
const questionRun = (fix: RedesignFixture, prompt: string, options: readonly string[]): CaptureRun =>
  conversation(fix, [
    text(fix.current.replyStart + "\n\n"),
    ...lookups(fix),
    ...finishedTest(fix, 52),
    advance(2_000),
    text(fix.current.replyMore + "\n\n"),
    { type: "tool-call-started", payload: { call_id: "call-4", tool_name: "ask_question", input: { question: prompt } } },
    { type: "question-asked", payload: { request_id: "question-1", questions: [{ text: prompt, options }] } },
  ]);

const openOldConversation = (driver: CaptureDriver): Promise<void> => driver.openConversation(OLD_CONVERSATION_TITLE[driver.lang]);

export const CAPTURE_STATES: CaptureState[] = [
  {
    // The conversation panel is closed in the design's empty state: only the rail shows.
    view: "empty",
    surfaces: BOTH,
    unbound: true,
    then: (driver) => driver.click(CONVERSATIONS),
  },
  {
    view: "streaming",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [
        text(fix.current.replyStart + "\n\n"),
        ...lookups(fix),
        advance(2_050),
        text(partialReply(fix.current.replyMore)),
      ]),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "tool",
    surfaces: BOTH,
    run: (fix) =>
      // Two seconds of look-ups, then the test run has been going for 47 s of its 120 s.
      conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), ...runningTest(fix)]),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    // Why each call failed, on its closed row (issue #42).
    view: "tool-failed",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [
        text(fix.current.replyStart + "\n\n"),
        ...failedCall(1, "write_file", { path: "docs/notes.md" }, "policy-denial", "write_file is denied by a permission rule", "policy"),
        ...failedCall(2, "run_command", { command: "git push" }, "policy-denial", "not in this repository", "hook"),
        ...failedCall(3, "run_command", { command: "npm test" }, "execution", "command failed with exit code 1: 1 failed"),
        ...failedCall(4, "edit_file", { path: "src/app.py" }, "validation", "stale edit rejected: src/app.py changed since it was last read in this session"),
        ...failedCall(5, "write_file", { path: "a.txt" }, "policy-denial", "recorded before the field existed"),
        ...failedCall(6, "web_fetch", { url: "https://example.com" }, "timeout", "web_fetch exceeded its 60.0s execution time limit"),
        text(fix.current.replyMore),
      ]),
    then: async (driver) => {
      await driver.clickIfExpanded(CONVERSATIONS);
      // At a narrow width the column is folded away.
      if (window.innerWidth < 800) await driver.click(ACTIVITY);
    },
  },
  {
    // Not one of the design's states: the transcript scrolled up while a long reply streams,
    // which is when "Jump to latest" is offered, so its strip and the text beside it can be looked at.
    view: "jump-latest",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [
        text(fix.current.replyStart + "\n\n"),
        ...lookups(fix),
        ...Array.from({ length: 8 }, () => text(fix.current.replyMore + "\n\n")),
        text(partialReply(fix.current.replyDone)),
      ]),
    then: async (driver) => {
      await driver.clickIfExpanded(CONVERSATIONS);
      await driver.scrollToTop(".messages");
    },
  },
  { view: "approval", surfaces: BOTH, run: (fix) => approvalRun(fix, fix.current.approval.file) },
  {
    // The person was away: the block says how long it has waited (#81).
    view: "approval-waited",
    surfaces: BOTH,
    run: (fix) => approvalRun(fix, fix.current.approval.file),
    // Only once the block is drawn: the web reads its events from a stream, a little later.
    then: async (driver) => {
      await driver.settle(500);
      advanceClock(134_000);
      await driver.settle(1_200);
    },
  },
  {
    // The same after two finished turns, with more of the reply to come (#153).
    view: "approval-history",
    surfaces: BOTH,
    run: (fix) => ({
      ...approvalRun(fix, fix.current.approval.file),
      earlier: fix.current.earlier.map(({ prompt, reply }) => ({ prompt, events: [text(reply)] })),
      later: [text(fix.current.replyDone)],
    }),
  },
  // The file-change grant (ADR 0031): the offer, the box ticked, the grant on, and a
  // file that asks all the same while it is on.
  { view: "file-grant-ask", surfaces: ["desktop"], run: offeringRun },
  { view: "file-grant-ticked", surfaces: ["desktop"], run: offeringRun, then: (driver) => driver.press(STOP_ASKING) },
  {
    view: "file-grant-on",
    surfaces: ["desktop"],
    run: (fix) =>
      grantedRun(fix, [
        ...edited("call-11", fix.current.approval.file),
        ...edited("call-12", "tests/unit/test_bridge.py"),
        text(fix.current.replyMore + "\n\n"),
        ...runningTest(fix),
      ]),
    // A narrow window opened the column for the approval; closed again, the line and the
    // status strip are what still says the grant is on.
    then: async (driver) => {
      await giveTheGrant(driver);
      await driver.clickIfExpanded(ACTIVITY);
    },
  },
  {
    view: "file-grant-guard",
    surfaces: ["desktop"],
    run: (fix) =>
      grantedRun(fix, [
        ...edited("call-11", fix.current.approval.file),
        ...editAsking("call-4", ".github/workflows/ci.yml", { old_string: "run: pytest -q", new_string: "run: pytest -q -x" }, false),
      ]),
    then: giveTheGrant,
  },
  // A path long enough to wrap over several lines of a narrow window (#153).
  { view: "long-path", surfaces: BOTH, run: (fix) => approvalRun(fix, fix.current.longFile) },
  {
    // The same with a runtime warning in the column, as every run of a model without a price has.
    view: "approval-warned",
    surfaces: BOTH,
    run: (fix) => {
      const run = approvalRun(fix, fix.current.approval.file);
      return { ...run, events: [NO_PRICE, ...run.events] };
    },
  },
  // An agent question waiting (#153): with options, free text, and one too long for its block.
  { view: "question", surfaces: BOTH, run: (fix) => questionRun(fix, fix.current.question.prompt, fix.current.question.options) },
  { view: "question-text", surfaces: BOTH, run: (fix) => questionRun(fix, fix.current.question.open, []) },
  { view: "question-long", surfaces: BOTH, run: (fix) => questionRun(fix, fix.current.question.long, fix.current.question.options) },
  {
    view: "end-completed",
    surfaces: BOTH,
    run: (fix) =>
      conversation(
        fix,
        [
          text(fix.current.replyStart + "\n\n"),
          ...lookups(fix),
          ...finishedTest(fix),
          text(fix.current.replyMore + "\n\n" + fix.current.replyDone),
          // The run took 41 s in all: 33 s of work and the time the reply took to write.
          advance(7_800),
          usage(2141, 185),
        ],
        { reason: "natural-completion", turns: 3 },
      ),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "end-stopped",
    surfaces: BOTH,
    run: (fix) =>
      conversation(
        fix,
        [
          text(fix.current.replyStart + "\n\n"),
          ...lookups(fix),
          advance(1_000),
          // The person presses Stop 9 s into the test run. The runtime reports no result for a call
          // its run is stopped under: the call stays open and the run ends `cancelled`, 12 s in.
          started(fix, 2),
          advance(9_000),
          text(fix.current.replyMore),
        ],
        { reason: "cancelled", turns: 1 },
      ),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "end-failed",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [advance(2_000)], { reason: "unrecoverable-error", turns: 0 }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "end-limited",
    surfaces: BOTH,
    run: (fix) =>
      conversation(
        fix,
        [
          text(fix.current.replyStart + "\n\n"),
          ...lookups(fix),
          ...finishedTest(fix),
          text(fix.current.replyMore + "\n\n" + fix.current.replyDone),
          // 6 min 12 s in all: the run kept going until it reached the limit.
          advance(338_800),
          usage(196000, 3349),
        ],
        { reason: "turn-budget-exhausted", turns: 12 },
      ),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  // Why a run ended, on its ending card (ADR 0026).
  {
    view: "end-auth-rejected",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [advance(2_000)], { reason: "unrecoverable-error", turns: 0, cause: "auth-rejected" }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "end-context-too-long",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [advance(2_000)], { reason: "unrecoverable-error", turns: 0, cause: "context-too-long" }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    // The conversation list stays open: it must say the same as the card.
    view: "end-output-limit",
    surfaces: BOTH,
    run: (fix) =>
      conversation(
        fix,
        [text(fix.current.replyStart + "\n\n"), ...lookups(fix), advance(9_000), text(partialReply(fix.current.replyMore))],
        { reason: "natural-completion", turns: 2, cause: "output-limit" },
      ),
  },
  {
    view: "end-declined",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [advance(2_000)], { reason: "natural-completion", turns: 1, cause: "declined" }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    // A cause newer than this client: the card shows the general text, never the code.
    view: "end-unknown-cause",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [advance(2_000)], { reason: "unrecoverable-error", turns: 0, cause: "not-a-known-cause" }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  // The runtime's warnings in the activity column (issue #46).
  {
    view: "notice-running",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [text(fix.current.replyStart + "\n\n"), NO_PRICE, ...lookups(fix), NO_PRICE, ...runningTest(fix)]),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "notice-long",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [
        text(fix.current.replyStart + "\n\n"),
        NO_PRICE,
        ...lookups(fix),
        NO_PRICE,
        ...moreReads(5),
        ...runningTest(fix),
      ]),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "notice-done",
    surfaces: BOTH,
    run: (fix) =>
      conversation(
        fix,
        [
          text(fix.current.replyStart + "\n\n"),
          NO_PRICE,
          ...lookups(fix),
          NO_PRICE,
          NO_LEDGER,
          ...finishedTest(fix),
          text(fix.current.replyDone),
          NO_PRICE,
          NO_LEDGER,
        ],
        { reason: "natural-completion", turns: 3 },
      ),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "notice-compacted",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), COMPACTED, ...runningTest(fix)]),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    // A before-message rule refused the message: its reason is on the ending card.
    view: "notice-blocked",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [warning("hooks", fix.labels.blockReason)], {
        reason: "cancelled",
        turns: 0,
        cause: "prompt-blocked",
      }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "longcode",
    surfaces: BOTH,
    run: (fix) => ({
      prompt: fix.longCode.user,
      title: fix.labels.codeTitle,
      events: [
        advance(41_000),
        text("```" + fix.longCode.lang + "\n" + fix.longCode.code + "\n```\n\nlog\n\n```\n" + fix.longCode.longLine + "\n```"),
      ],
      end: { reason: "natural-completion", turns: 3 },
    }),
    then: (driver) => driver.clickIfExpanded(CONVERSATIONS),
  },
  {
    view: "inspection",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), ...runningTest(fix)]),
    // The design shows the conversation panel closed and the foot of the activity column opened.
    then: async (driver) => {
      await driver.clickIfExpanded(CONVERSATIONS);
      await driver.click(INSPECTION);
    },
  },
  {
    // The first section of the window: the provider on desktop (the web has none and opens on Memory).
    view: "settings",
    surfaces: BOTH,
    then: async (driver) => {
      await driver.click(SETTINGS);
      await driver.click(PROVIDER_SECTION);
    },
  },
  // Every other section of the settings screen, once each.
  ...SETTINGS_SECTIONS.map(
    ({ view, name, surfaces }): CaptureState => ({
      view,
      surfaces,
      then: async (driver) => {
        await driver.click(SETTINGS);
        await driver.click(name);
      },
    }),
  ),
  {
    view: "sidebar",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), ...runningTest(fix)]),
  },
  {
    // Meant for narrow widths (--width 800): the panel is closed there until the rail opens it as an overlay.
    view: "narrow-panel",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), ...runningTest(fix)]),
    then: (driver) => driver.click(CONVERSATIONS),
  },
  {
    // Meant for narrow widths: the folded activity column opened under the conversation.
    view: "narrow-activity",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), ...runningTest(fix)]),
    then: (driver) => driver.click(ACTIVITY),
  },
  {
    // Meant for narrow widths: the ending with two actions, in the opened activity column.
    view: "narrow-auth-rejected",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [advance(2_000)], { reason: "unrecoverable-error", turns: 0, cause: "auth-rejected" }),
    then: (driver) => driver.click(ACTIVITY),
  },
  {
    // The source shows the token typed in: sixteen dots. Nothing is submitted or stored.
    view: "login",
    surfaces: ["web"],
    signedOut: true,
    then: (driver) => driver.fill('input[type="password"]', "x".repeat(16)),
  },
];

// Reading an earlier conversation (ADR 0029, issue #105).
CAPTURE_STATES.push(
  { view: "old-read", surfaces: ["web"], old: "messages", then: openOldConversation },
  {
    // The last run's tools, with the one that failed opened.
    view: "old-tools",
    surfaces: ["web"],
    old: "messages",
    then: async (driver) => {
      await openOldConversation(driver);
      [...document.querySelectorAll<HTMLButtonElement>("button.used-tools")].pop()?.click();
      await driver.settle();
      document.querySelector<HTMLButtonElement>('.tool-card[data-state="failure"] .tool-card-header')?.click();
      await driver.settle();
    },
  },
  // Its last run failed: Retry stands on the line that says so (#81).
  { view: "old-refused", surfaces: ["web"], old: "refused", then: openOldConversation },
  { view: "old-loading", surfaces: ["web"], old: "loading", then: openOldConversation },
  { view: "old-failed", surfaces: ["web"], old: "failed", then: openOldConversation },
  { view: "old-empty", surfaces: ["web"], old: "empty", then: openOldConversation },
);

// Writing on in it (ADR 0029, issue #48).
const reopening = (view: string, reopen: CaptureReopening): CaptureState => ({
  view,
  surfaces: ["web"],
  old: "messages",
  reopen,
  then: async (driver) => {
    await openOldConversation(driver);
    await driver.send(NEXT_MESSAGE[driver.lang]);
  },
});
/** The reply that comes then, `ms` after the message was sent. */
const nextReply = (ms: number) => (lang: FixtureLocale): RawEvent[] => [
  advance(1_200),
  text(NEXT_REPLY[lang][0]),
  advance(700),
  { type: "tool-call-started", payload: { call_id: "new-1", tool_name: "grep", input: { pattern: '"vite"', path: "apps/desktop/package.json" } } },
  advance(400),
  {
    type: "tool-call-completed",
    payload: { call_id: "new-1", outcome: "success", duration_seconds: 0.4, outputs: [{ kind: "text", text: 'apps/desktop/package.json:31: "vite": "^6.0.0"' }] },
  },
  advance(1_900),
  text(NEXT_REPLY[lang][1]),
  advance(ms - 4_200),
];
const stoppedReply = reopening("reopen-stopped", { answer: "opened", cost: "0.011", events: nextReply(14_000) });
CAPTURE_STATES.push(
  {
    view: "reopen-ready",
    surfaces: ["web"],
    old: "messages",
    then: async (driver) => {
      await openOldConversation(driver);
      document.querySelector<HTMLTextAreaElement>("form textarea")?.focus();
    },
  },
  reopening("reopen-opening", { answer: "never" }),
  reopening("reopen-after", { answer: "opened", cost: "0.006", events: nextReply(6_000) }),
  reopening("reopen-model", { answer: "opened", model: "claude-opus-5-5", cost: "0.019", events: nextReply(6_000) }),
  reopening("reopen-ending", { answer: "the conversation is still ending" }),
  reopening("reopen-busy", { answer: "a run is already active" }),
  {
    ...stoppedReply,
    then: async (driver) => {
      await stoppedReply.then?.(driver);
      await driver.click(STOP);
    },
  },
);

// Forking it (ADR 0029, issue #152): at its first answer, or at its last one.
const forking = (view: string, fork: CaptureFork, then?: (driver: CaptureDriver) => Promise<void>, at: "first" | "last" = "first", press = true): CaptureState => ({
  view: `fork-${view}`,
  surfaces: ["web"],
  old: "messages",
  fork,
  then: async (driver) => {
    await openOldConversation(driver);
    const answers = document.querySelectorAll(".message-assistant");
    const answer = answers[at === "first" ? 1 : answers.length - 1]!;
    // The keyboard focus shows a message's actions, as the pointer over it does.
    const button = [...answer.querySelectorAll<HTMLButtonElement>(".message-actions button")].pop()!;
    button.focus({ preventScroll: true });
    if (press) button.click();
    await driver.settle(500);
    await then?.(driver);
  },
});
const writeOn = (driver: CaptureDriver) => driver.send(BRANCH_MESSAGE[driver.lang]);
CAPTURE_STATES.push(
  forking("ready", {}),
  forking("after", {}, writeOn),
  forking("top", {}, async (driver) => {
    await writeOn(driver);
    await driver.scrollToTop(".messages");
  }),
  forking("writing", { replying: true }, async (driver) => {
    // Every message's actions, as a touch screen draws them.
    document.head.append(Object.assign(document.createElement("style"), { textContent: ".message-actions { opacity: 1; }" }));
    await writeOn(driver);
  }),
  forking("gone", { originDeleted: true }),
  forking("long", { longTitle: true }),
  forking("old", {}, undefined, "last", false),
  forking("cut", { cutOff: true }, undefined, "last", false),
  forking("refused", { refused: "this server cannot fork conversations" }, undefined, "last"),
  forking("refused-unfinished", { refused: "the conversation cannot be forked there" }, undefined, "last"),
);

export function captureState(view: string): CaptureState | undefined {
  return CAPTURE_STATES.find((state) => state.view === view);
}
