/**
 * What a person reads in the desktop window, not what the runtime writes (issues #31, #62, #106):
 * no id, hash, JSON, enum name or ISO timestamp where a sentence belongs, in either language.
 */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { RawEvent } from "@web/api/types";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { SidecarTransport } from "../sidecar";

const SID = "abcdef0123456789";
const HASH = "sha256:deadbeef0123456789abcdef";

type Api = Record<string, unknown>;

function installApi(extra: Api = {}) {
  (window as unknown as { loopplaneDesktop: Api }).loopplaneDesktop = {
    providers: { get: async () => null, catalog: async () => [] },
    inspection: {
      get: async () => ({ session_id: SID, tools: [], skills: [], mcp: [], memory: [] }),
    },
    agentControls: {
      get: async () => ({
        default_mode: null,
        selectable_modes: [],
        active_run: null,
        last_accepted_run: { mode: "plan" },
        budget: {
          tracking: "available",
          pricing: "unknown",
          session_guard: "unknown",
          monthly_guard: "unknown",
        },
        actions: [],
      }),
    },
    capabilities: {
      list: async () => ({
        capabilities: [
          { id: "memory", label: "Memory", available: true, actions: ["refresh"], status: "available" },
        ],
      }),
      invokeAction: async () => ({ capabilities: [] }),
    },
    cost: {
      get: async () => ({
        session: { status: "unavailable", usd: null },
        monthly: { status: "unavailable", usd: null },
      }),
    },
    governance: {
      modelDefault: { get: async () => ({ models: [], default: { status: "fallback" } }) },
    },
    audit: {
      list: async () => ({
        entries: [
          {
            audit_id: "a1",
            session_id: SID,
            turn_ordinal: 1,
            checkpoint_sequence: 3,
            recorded_at: "2026-12-09T10:11:12.345678+00:00",
            state: "completed",
            termination_reason: "natural-completion",
            turns_taken: 1,
          },
        ],
      }),
    },
    ...extra,
  };
}

function transport(overrides: Partial<Record<string, unknown>> = {}): SidecarTransport {
  return {
    run: async function* () {
      /* no events */
    },
    answerApproval: () => undefined,
    answerQuestion: () => undefined,
    cancel: () => undefined,
    status: async () => ({ ready: true }),
    dispose: async () => undefined,
    listSessions: async () => [{ session_id: SID, title: null }],
    listProjects: async () => [],
    listWorkspaces: async () => [],
    setDraft: () => undefined,
    clearDraft: () => undefined,
    resume: async () => undefined,
    release: async () => undefined,
    sessionHistory: async () => ({ entries: [] }),
    activeSessionId: null,
    activeSubscriptionId: null,
    ...overrides,
  } as unknown as SidecarTransport;
}

async function mount(locale: "en" | "zh-TW", t: SidecarTransport, resume: string | null = SID) {
  localStorage.setItem("loopplane-locale", locale);
  render(
    <DesktopI18nProvider>
      <App transport={t} resumeSessionId={resume} />
    </DesktopI18nProvider>,
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
}

async function openSettings(tab: string) {
  fireEvent.click(screen.getByRole("button", { name: /^(Settings|設定)$/ }));
  fireEvent.click(await screen.findByRole("tab", { name: tab }));
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
}

async function run(t: SidecarTransport) {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
  fireEvent.click(document.querySelector("button[type=submit]")!);
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 100));
  });
  void t;
}

beforeEach(() => installApi());
afterEach(() => {
  cleanup();
  localStorage.clear();
  delete (window as unknown as { loopplaneDesktop?: unknown }).loopplaneDesktop;
});

describe.each([
  ["en", "New conversation"],
  ["zh-TW", "新對話"],
] as const)("a conversation with no stored title (%s)", (locale, untitled) => {
  it("is named the same in the list, the tab and the header, never by its id (#62)", async () => {
    await mount(locale, transport());

    const hex = SID.slice(0, 8);
    expect(document.body.textContent).not.toContain(hex);
    const row = within(screen.getByTestId("session-list")).getByRole("button", { name: new RegExp(untitled) });
    expect(row).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(untitled);
    expect(document.querySelector(".pane-tab-title")).toHaveTextContent(untitled);
  });
});

describe("the list while the first run is going (#62)", () => {
  it("lists the conversation that is running, not 'no conversations yet'", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const t = transport({
      listSessions: async () => [],
      activeSessionId: SID,
      run: async function* () {
        yield { type: "assistant-output-increment", payload: { text: "partial", turn_index: 0 } } as RawEvent;
        await gate;
      },
    });
    await mount("en", t, null);

    await run(t);

    const list = screen.getByTestId("session-list");
    expect(list).not.toHaveTextContent("No conversations yet");
    expect(within(list).getByText("New conversation")).toBeInTheDocument();
    release();
  });
});

describe("tool cards (#62)", () => {
  const events: RawEvent[] = [
    { type: "tool-call-started", payload: { call_id: "c1", tool_name: "read_file", input: { path: "a.txt" } } },
    { type: "tool-call-completed", payload: { call_id: "c1", outcome: "success", result: "hello", artifact_reference: HASH } },
    {
      type: "tool-call-started",
      payload: {
        call_id: "c2",
        tool_name: "ask_user",
        input: { questions: [{ text: "Which colour?", options: ["red", "blue"] }] },
      },
    },
    { type: "tool-call-completed", payload: { call_id: "c2", outcome: "success", result: "red" } },
    { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } },
  ] as RawEvent[];

  async function finishedRun() {
    const t = transport({
      activeSessionId: SID,
      run: async function* () {
        for (const event of events) yield event;
      },
    });
    await mount("en", t);
    await run(t);
    for (const header of document.querySelectorAll(".tool-card-header")) fireEvent.click(header);
  }

  it("shows no raw hash under a read_file header", async () => {
    await finishedRun();

    expect(document.body.textContent).not.toContain("sha256:");
    expect(document.querySelector(".tool-reference")).toBeNull();
  });

  it("shows an answered question as its text, not as JSON", async () => {
    await finishedRun();

    const card = screen.getByText("ask_user").closest("[data-testid=tool-card]") as HTMLElement;
    expect(card).toHaveTextContent("Which colour?");
    expect(card).toHaveTextContent("red, blue");
    expect(card.textContent).not.toContain('"text"');
    expect(card.textContent).not.toContain("[");
  });
});

describe("settings (#31, #62)", () => {
  it("words a capability's action in the window's language and still sends the action (#62)", async () => {
    let invoked: unknown[] = [];
    installApi({
      capabilities: {
        list: async () => ({
          capabilities: [
            { id: "memory", label: "Memory", available: true, actions: ["refresh"], status: "available" },
          ],
        }),
        invokeAction: async (...args: unknown[]) => {
          invoked = args;
          return { capabilities: [] };
        },
      },
    });
    await mount("zh-TW", transport());
    await openSettings("功能");

    const button = await screen.findByRole("button", { name: "重新整理" });
    expect(screen.queryByRole("button", { name: "refresh" })).toBeNull();
    fireEvent.click(button);
    await waitFor(() => expect(invoked).toEqual(["memory", "refresh"]));
  });

  it.each([
    ["en", "Model default"],
    ["zh-TW", "預設模型"],
  ] as const)("does not head the model default panel with 'fallback' (%s) (#62)", async (locale, tab) => {
    await mount(locale, transport());
    await openSettings(tab);

    const panel = await screen.findByRole("tabpanel");
    await waitFor(() => expect(panel.querySelector(".settings-state")).not.toBeNull());
    expect(panel.textContent).not.toMatch(/fallback|備用/);
  });

  it.each([
    ["en", "Agent controls", "Last accepted run", "Planning only"],
    ["zh-TW", "代理控制", "上次接受的執行", "只做規劃"],
  ] as const)("words the last accepted mode, not its id (%s) (#31)", async (locale, tab, label, word) => {
    await mount(locale, transport());
    await openSettings(tab);

    const row = (await screen.findByText(label)).parentElement as HTMLElement;
    expect(row).toHaveTextContent(word);
    expect(row.textContent).not.toMatch(/\bplan\b/);
  });
});

describe("the turn audit in backup and restore (#62)", () => {
  it.each([
    ["en", /Dec(ember)? \d+, 2026/, "natural-completion"],
    ["zh-TW", /2026/, "natural-completion"],
  ] as const)("shows readable endings and a localized date (%s)", async (locale, date, rawReason) => {
    await mount(locale, transport());
    fireEvent.click(screen.getByRole("button", { name: /^(Backup and restore|備份與還原)$/ }));

    const audit = await screen.findByRole("region", { name: /^(Turn audit|回合稽核)$/ });
    expect(audit.textContent).not.toContain(rawReason);
    expect(audit.textContent).not.toContain("2026-12-09T");
    expect(audit.textContent).not.toContain("+00:00");
    expect(audit.textContent).toMatch(date);
  });
});

describe.each([
  ["en", "Message blocked", "Cancelled"],
  ["zh-TW", "訊息被擋下", "已取消"],
] as const)("a message a rule blocked (%s, #46)", (locale, header, cancelled) => {
  it("reads as blocked in the header, as the card says, not as cancelled", async () => {
    const t = transport({
      activeSessionId: SID,
      run: async function* () {
        yield { type: "diagnostic", payload: { severity: "warning", category: "hooks", message: "RULE-TEXT" } } as RawEvent;
        yield { type: "run-terminated", payload: { reason: "cancelled", turns_taken: 0, cause: "prompt-blocked" } } as RawEvent;
      },
    });
    await mount(locale, t);

    await run(t);

    const chip = screen.getByTestId("runtime-status");
    expect(chip).toHaveTextContent(header);
    expect(chip).not.toHaveTextContent(cancelled);
    expect(chip).toHaveAttribute("data-ending", "failed");
    expect(within(chip).getByRole("status").getAttribute("aria-label")).toContain(header);
    expect(screen.getByTestId("run-ending")).toHaveTextContent("RULE-TEXT");
  });
});

describe.each([
  ["en", "Reply cut off", "Stopped at a limit", "The reply was cut off at the output limit.", "Finished"],
  ["zh-TW", "回覆被截斷", "已達上限而停止", "回覆達到輸出上限而被截斷。", "已完成"],
] as const)("a reply cut at the output limit (%s, ADR 0026)", (locale, header, listWord, sentence, finished) => {
  it("reads as cut in the header when the context window filled up", async () => {
    const t = transport({
      activeSessionId: SID,
      run: async function* () {
        yield { type: "assistant-output-increment", payload: { text: "half", turn_index: 0 } } as RawEvent;
        yield {
          type: "run-terminated",
          payload: { reason: "natural-completion", turns_taken: 1, cause: "context-too-long" },
        } as RawEvent;
      },
    });
    await mount(locale, t);

    await run(t);

    const chip = screen.getByTestId("runtime-status");
    expect(chip).toHaveTextContent(header);
    expect(chip).not.toHaveTextContent(finished);
    expect(chip).toHaveAttribute("data-ending", "limited");
  });

  it("reads as cut in the header, the announcement, the list and the card", async () => {
    const t = transport({
      activeSessionId: SID,
      run: async function* () {
        yield { type: "assistant-output-increment", payload: { text: "half", turn_index: 0 } } as RawEvent;
        yield {
          type: "run-terminated",
          payload: { reason: "natural-completion", turns_taken: 1, cause: "output-limit" },
        } as RawEvent;
      },
    });
    await mount(locale, t);

    await run(t);

    const chip = screen.getByTestId("runtime-status");
    expect(chip).toHaveTextContent(header);
    expect(chip).not.toHaveTextContent(finished);
    expect(chip).toHaveAttribute("data-ending", "limited");
    expect(within(chip).getByRole("status").getAttribute("aria-label")).toContain(header);
    expect(within(screen.getByTestId("session-list")).getByRole("button", { name: new RegExp(listWord) })).toBeInTheDocument();
    expect(screen.getByTestId("run-ending")).toHaveAttribute("data-state", "limited");
    expect(screen.getByTestId("run-ending")).toHaveTextContent(sentence);
  });
});

describe.each([
  ["en", "Agent controls", "Host default", "Unknown"],
  ["zh-TW", "代理控制", "主機預設", "未知"],
] as const)("values the runtime projects (%s, #110)", (locale, tab, hostDefault, unknown) => {
  it("reads as words in the session line", async () => {
    installApi({
      agentControls: {
        get: async () => ({
          default_mode: null,
          selectable_modes: [],
          active_run: null,
          last_accepted_run: { mode: "host-default" },
          budget: { tracking: "available", pricing: "unknown", session_guard: "unknown", monthly_guard: "unknown" },
          actions: [],
        }),
      },
    });
    await mount(locale, transport());

    await waitFor(() => {
      const items = [...document.querySelectorAll(".session-context-item")].map((node) => node.textContent);
      expect(items).toContain(hostDefault);
    });
    expect(document.body.textContent).not.toContain("host-default");
  });

  it("reads as words under Agent controls", async () => {
    await mount(locale, transport());
    await openSettings(tab);

    const values = [...document.querySelectorAll(".agent-control-facts dd")].map((node) => node.textContent);
    // Pricing, and the message, conversation, monthly and pre-turn guards.
    expect(values.filter((value) => value === unknown)).toHaveLength(5);
    expect(values).not.toContain("unknown");
    if (locale === "en") {
      for (const value of values) expect(value, String(value)).toMatch(/^[^a-z]/);
    }
  });
});

it("still shows a permission mode it has no word for as the runtime wrote it", async () => {
  installApi({
    agentControls: {
      get: async () => ({
        default_mode: null,
        selectable_modes: [],
        active_run: null,
        last_accepted_run: { mode: "someFutureMode" },
        budget: { tracking: "available", pricing: "unknown", session_guard: "unknown", monthly_guard: "unknown" },
        actions: [],
      }),
    },
  });
  await mount("en", transport());

  expect(await screen.findByText("someFutureMode", { selector: ".session-context-item" })).toBeInTheDocument();
});
