// The capture states for the redesign's `visual` gates (issue #72), shared by the
// web and desktop capture entries. Each state says which surfaces draw it, the run
// the scripted host plays once the fixture prompt is sent, and any steps after it.
//
// To add a state: add one entry to CAPTURE_STATES (and its text to ../redesign.ts
// when the fixture has none yet), then `npm run capture -- --view <name>`.

import type { RawEvent } from "../../state/chat";
import type { FixtureLocale, RedesignFixture } from "../redesign";

export type CaptureSurface = "desktop" | "web";
export type CaptureTheme = "light" | "dark";

/** What the scripted host plays after the prompt is sent. */
export interface CaptureRun {
  prompt: string;
  events: RawEvent[];
  /** How the run ends. Absent while it is still going: a running tool, a waiting approval. */
  end?: { reason: string; turns: number };
}

/** Accessible names of a control, per surface and language. */
export type ControlName = Partial<Record<CaptureSurface, Record<FixtureLocale, string>>>;

export interface CaptureDriver {
  surface: CaptureSurface;
  lang: FixtureLocale;
  fix: RedesignFixture;
  /** Click the button whose accessible name or text is this control's name. */
  click(name: ControlName): Promise<void>;
  /** Let pending renders and timers settle. */
  settle(ms?: number): Promise<void>;
}

export interface CaptureState {
  view: string;
  surfaces: CaptureSurface[];
  /** Shown before signing in (web login). */
  signedOut?: boolean;
  run?: (fix: RedesignFixture) => CaptureRun;
  /** Steps after the run has played, such as opening a panel. */
  then?: (driver: CaptureDriver) => Promise<void>;
  /** Set while the current layout cannot draw this state yet: what the capture shows instead. */
  stub?: string;
}

// ---- Events built from the fixture conversation ----------------------------

const text = (value: string): RawEvent => ({ type: "assistant-output-increment", payload: { text: value } });

const toolInputs = (fix: RedesignFixture): Record<string, unknown>[] => {
  const [grep, read, run] = fix.current.tools;
  const [pattern, path] = grep!.target.split(/\s{2,}\S+\s{2,}/);
  return [{ pattern, path }, { path: read!.target }, { command: run!.target }];
};

const started = (fix: RedesignFixture, index: number): RawEvent => ({
  type: "tool-call-started",
  payload: { call_id: `call-${index + 1}`, tool_name: fix.current.tools[index]!.name, input: toolInputs(fix)[index] },
});

const completed = (index: number, result: string, outcome: "success" | "failure" = "success"): RawEvent => ({
  type: "tool-call-completed",
  payload: { call_id: `call-${index + 1}`, outcome, outputs: [{ kind: "text", text: result }] },
});

/** The two finished look-ups every run in the fixture starts with. */
const lookups = (fix: RedesignFixture): RawEvent[] => [
  started(fix, 0),
  completed(0, fix.current.tools[0]!.result),
  started(fix, 1),
  completed(1, fix.current.tools[1]!.result),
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

const finishedTest = (fix: RedesignFixture): RawEvent[] => [started(fix, 2), completed(2, fix.labels.testResult)];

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
  { view: "settings-workspace", name: section("Workspace", "工作區"), surfaces: BOTH },
  { view: "settings-schedules", name: section("Schedules", "排程"), surfaces: BOTH },
  { view: "settings-model-default", name: section("Model default", "預設模型"), surfaces: BOTH },
];
const CONVERSATIONS: ControlName = {
  desktop: { en: "Conversations", "zh-TW": "對話" },
  web: { en: "Conversations", "zh-TW": "對話" },
};
const ACTIVITY: ControlName = {
  desktop: { en: "Activity", "zh-TW": "活動" },
  web: { en: "Activity", "zh-TW": "活動" },
};
const INSPECT: ControlName = {
  web: { en: "Inspect", "zh-TW": "檢視" },
};

export const CAPTURE_STATES: CaptureState[] = [
  {
    // The conversation panel is closed in the design's empty state: only the rail shows.
    view: "empty",
    surfaces: BOTH,
    then: (driver) => driver.click(CONVERSATIONS),
  },
  {
    view: "streaming",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), text(partialReply(fix.current.replyMore))]),
  },
  {
    view: "tool",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), started(fix, 2)]),
  },
  {
    view: "approval",
    surfaces: BOTH,
    run: (fix) =>
      conversation(fix, [
        text(fix.current.replyStart + "\n\n"),
        ...lookups(fix),
        ...finishedTest(fix),
        text(fix.current.replyMore + "\n\n"),
        {
          type: "tool-call-started",
          payload: {
            call_id: "call-4",
            tool_name: fix.current.approval.tool,
            input: { path: fix.current.approval.file, content: fix.current.approval.diff.join("\n") },
          },
        },
        {
          type: "approval-requested",
          payload: {
            request_id: "approval-1",
            tool_name: fix.current.approval.tool,
            call_id: "call-4",
            input_summary: fix.current.approval.file,
          },
        },
      ]),
  },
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
          usage(2141, 185),
        ],
        { reason: "natural-completion", turns: 3 },
      ),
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
          started(fix, 2),
          completed(2, fix.labels.cancelled, "failure"),
          text(fix.current.replyMore),
        ],
        { reason: "cancelled", turns: 1 },
      ),
  },
  {
    view: "end-failed",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [], { reason: "unrecoverable-error", turns: 0 }),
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
          usage(196000, 3349),
        ],
        { reason: "turn-budget-exhausted", turns: 12 },
      ),
  },
  {
    view: "longcode",
    surfaces: BOTH,
    run: (fix) => ({
      prompt: fix.longCode.user,
      events: [
        text("```" + fix.longCode.lang + "\n" + fix.longCode.code + "\n```\n\nlog\n\n```\n" + fix.longCode.longLine + "\n```"),
      ],
      end: { reason: "natural-completion", turns: 1 },
    }),
  },
  {
    view: "inspection",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), started(fix, 2)]),
    then: async (driver) => {
      if (driver.surface === "web") await driver.click(INSPECT);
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
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), started(fix, 2)]),
  },
  {
    // Meant for narrow widths (--width 800): the panel is closed there until the rail opens it as an overlay.
    view: "narrow-panel",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), started(fix, 2)]),
    then: (driver) => driver.click(CONVERSATIONS),
  },
  {
    // Meant for narrow widths: the folded activity column opened under the conversation.
    view: "narrow-activity",
    surfaces: BOTH,
    run: (fix) => conversation(fix, [text(fix.current.replyStart + "\n\n"), ...lookups(fix), started(fix, 2)]),
    then: (driver) => driver.click(ACTIVITY),
  },
  { view: "login", surfaces: ["web"], signedOut: true },
];

export function captureState(view: string): CaptureState | undefined {
  return CAPTURE_STATES.find((state) => state.view === view);
}
