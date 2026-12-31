import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { generatedCapabilityFixtures, generatedSessionEventFixtures } from "@web/api/generated";
import type {
  ManagedSchedule,
  McpConfiguration,
  ModelDefault,
  RawEvent,
  WorkspaceContext,
} from "@web/api/types";

import {
  App,
  monthlyCostLineText,
  narrowCostPart,
  sessionCostStripText,
} from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { SidecarTransport } from "../sidecar";

function stubTransport(
  events: RawEvent[],
  overrides: Partial<
    Pick<
      SidecarTransport,
      "answerApproval" | "answerQuestion" | "cancel" | "status" | "dispose"
    >
  > = {},
): SidecarTransport {
  return {
    run: async function* () {
      for (const event of events) yield event;
    },
    answerApproval: () => undefined,
    answerQuestion: () => undefined,
    cancel: () => undefined,
    status: async () => ({ ready: true }),
    dispose: async () => undefined,
    listSessions: async () => [],
    listProjects: async () => [],
    listWorkspaces: async () => [],
    setDraft: () => undefined,
    clearDraft: () => undefined,
    activeSessionId: null,
    activeSubscriptionId: null,
    ...overrides,
  } as unknown as SidecarTransport;
}

describe("App (desktop single-session composition, T031)", () => {
  it("preserves the shared approval decision contract", async () => {
    const answerApproval = vi.fn();
    const transport = stubTransport(
      [
        {
          type: "approval-requested",
          payload: { request_id: "approval-1", tool_name: "danger", input_summary: "x" },
        },
      ],
      { answerApproval },
    );

    render(<App transport={transport} />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "run it" } });
    fireEvent.click(screen.getByText("Send"));
    fireEvent.click(await screen.findByText("Allow"));

    expect(answerApproval).toHaveBeenCalledWith("approval-1", true);
  });

  it("preserves the shared question answer contract", async () => {
    const answerQuestion = vi.fn();
    const transport = stubTransport(
      [
        {
          type: "question-asked",
          payload: {
            request_id: "question-1",
            questions: [{ text: "Pick one", options: ["A", "B"] }],
          },
        },
      ],
      { answerQuestion },
    );

    render(<App transport={transport} />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "ask" } });
    fireEvent.click(screen.getByText("Send"));
    fireEvent.click(await screen.findByRole("radio", { name: "A" }));
    fireEvent.click(within(screen.getByTestId("question")).getByText("Send"));

    expect(answerQuestion).toHaveBeenCalledWith("question-1", ["A"]);
  });

  it("offers the message actions the shared list already supported", async () => {
    // MessageList has carried Fork and Regenerate since it was extracted;
    // Desktop passed neither, so both controls were simply absent.
    const transport = stubTransport([
      { type: "assistant-output-increment", payload: { text: "an answer", turn_index: 0 } },
      { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } },
    ]);
    render(<App transport={transport} />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), {
      target: { value: "first question" },
    });
    fireEvent.click(screen.getByText("Send"));
    await waitFor(() => expect(screen.getByText("an answer")).toBeInTheDocument());

    // Regenerate resends the last user prompt rather than an empty turn.
    fireEvent.click(await screen.findByText("Regenerate"));

    await waitFor(() =>
      expect(screen.getAllByText("first question").length).toBeGreaterThan(1),
    );
  });

  it("renders a streamed run over the sidecar transport", async () => {
    const transport = stubTransport([
      { type: "assistant-output-increment", payload: { text: "hi there", turn_index: 0 } },
      { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } },
    ]);
    render(<App transport={transport} />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "hello" } });
    fireEvent.click(screen.getByText("Send"));
    await waitFor(() => expect(screen.getByText("hi there")).toBeInTheDocument());
    expect(screen.getByText("hello")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("runtime-status").textContent).toMatch(/finished/i),
    );
  });

  it("exposes cancel during a run", async () => {
    const cancel = vi.fn();
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const transport = {
      run: async function* () {
        yield {
          type: "assistant-output-increment",
          payload: { text: "partial", turn_index: 0 },
        } as RawEvent;
        await gate;
      },
      answerApproval: () => undefined,
      answerQuestion: () => undefined,
      cancel,
      status: async () => ({ ready: true }),
      dispose: async () => undefined,
    } as unknown as SidecarTransport;

    render(<App transport={transport} />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByText("Send"));
    await screen.findByText("partial");
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(cancel).toHaveBeenCalled();
    release();
  });

  describe("who stopped a cancelled run", () => {
    function cancellable(cancelled: () => void = () => undefined) {
      let release!: () => void;
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      const transport = {
        run: async function* () {
          yield { type: "assistant-output-increment", payload: { text: "partial", turn_index: 0 } } as RawEvent;
          await gate;
          yield { type: "run-terminated", payload: { reason: "cancelled", turns_taken: 1 } } as RawEvent;
        },
        answerApproval: () => undefined,
        answerQuestion: () => undefined,
        cancel: cancelled,
        status: async () => ({ ready: true }),
        dispose: async () => undefined,
      } as unknown as SidecarTransport;
      return { transport, release };
    }

    async function start(transport: SidecarTransport) {
      render(<App transport={transport} />);
      fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
      fireEvent.click(screen.getByText("Send"));
      await screen.findByText("partial");
    }

    it("says the person stopped it when they pressed Stop", async () => {
      const { transport, release } = cancellable();
      await start(transport);

      fireEvent.click(screen.getByRole("button", { name: "Stop" }));
      release();

      const ending = await screen.findByTestId("run-ending");
      expect(ending).toHaveTextContent("Stopped by you");
      expect(ending).toHaveTextContent("The partial reply is kept. Tools that were running were cancelled.");
    });

    it("still says what is kept when the run was cancelled without a Stop press", async () => {
      const { transport, release } = cancellable();
      await start(transport);

      release();

      const ending = await screen.findByTestId("run-ending");
      expect(ending).toHaveTextContent("The partial reply is kept. Tools that were running were cancelled.");
    });
  });

  it("keeps one-run permission selection as a draft until the local host accepts submit", async () => {
    const previousApi = window.loopplaneDesktop;
    const getAgentControls = vi.fn().mockResolvedValue({
      default_mode: null,
      selectable_modes: [{ id: "plan", kind: "plan", summary: "" }],
      active_run: { mode: "ask", state: "active", planActive: false },
      last_accepted_run: { mode: "ask", state: "settled", planActive: false },
      budget: { tracking: "unavailable", pricing: "unpriced" },
      actions: ["select_permission_mode"],
      unavailable: false,
    });
    window.loopplaneDesktop = {
      inspection: { get: vi.fn().mockResolvedValue({ skills: [], tools: [], mcp: [], memory: [] }) },
      agentControls: { get: getAgentControls },
      capabilities: { list: vi.fn().mockResolvedValue({ capabilities: [] }), invokeAction: vi.fn() },
    } as never;
    const runs: Array<{ prompt: string; options: unknown }> = [];
    const transport = {
      ...stubTransport([]),
      activeSessionId: "session-1",
      run: async function* (prompt: string, options: unknown) {
        runs.push({ prompt, options });
        yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
      },
    } as unknown as SidecarTransport;

    try {
      render(<App transport={transport} resumeSessionId="session-1" />);
      await waitFor(() => expect(getAgentControls).toHaveBeenCalledWith("session-1"));
      fireEvent.click(screen.getByRole("button", { name: "Settings" }));
      const agentControlsTab = screen.getByRole("tab", { name: "Agent controls" });
      fireEvent.click(agentControlsTab);
      await waitFor(() => expect(agentControlsTab).toHaveAttribute("aria-selected", "true"));
      await screen.findByText("Active run");
      const select = await screen.findByLabelText("Permission mode for next run");
      fireEvent.change(select, { target: { value: "plan" } });

      expect(screen.getByText(/Draft for next run/)).toHaveTextContent("plan");
      expect(screen.getByText("Active run").nextSibling).toHaveTextContent("ask");
      expect(screen.getByText("Last accepted run").nextSibling).toHaveTextContent("ask");

      fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
      fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "second" } });
      fireEvent.click(screen.getByText("Send"));
      await waitFor(() => expect(runs).toHaveLength(1));
      expect(runs[0]).toEqual({ prompt: "second", options: { workspaceId: undefined, permissionMode: "plan" } });

      fireEvent.click(screen.getByRole("button", { name: "Settings" }));
      fireEvent.click(screen.getByRole("tab", { name: "Agent controls" }));
      await waitFor(() => expect(screen.queryByText(/Draft for next run/)).toBeNull());
    } finally {
      window.loopplaneDesktop = previousApi;
    }
  });

  it("recovers from an initializing status when main reports runtime ready", async () => {
    const previousApi = window.loopplaneDesktop;
    let statusHandler: ((event: unknown) => void) | null = null;
    window.loopplaneDesktop = {
      app: {
        status: async () => ({ ready: false }),
        shutdown: async () => ({ ok: true }),
        subscribeStatus: (handler: (event: unknown) => void) => {
          statusHandler = handler;
          return () => {
            statusHandler = null;
          };
        },
      },
    } as never;

    try {
      render(<App transport={stubTransport([])} initialPhase="starting" />);
      await waitFor(() =>
        expect(screen.getByTestId("runtime-status")).toHaveTextContent(/starting/i),
      );
      act(() => {
        statusHandler?.({ method: "runtime.state", params: { state: "ready" } });
      });
      await waitFor(() =>
        expect(screen.getByTestId("runtime-status")).toHaveTextContent(/ready/i),
      );
      // The visible text is the short human form, but `Wait-RuntimeUsable` in
      // scripts/smoke-desktop-artifact.ps1 matches /usable/ against this group's
      // descendant accessible names. Losing that word fails the packaged smoke
      // with `runtime_not_usable`, so it is pinned separately from the copy.
      expect(
        screen.getByRole("status", { name: /usable/i }),
      ).toBeInTheDocument();
    } finally {
      window.loopplaneDesktop = previousApi;
    }
  });

  it("projects a public-safe main-process failure into the visible diagnostic group", async () => {
    const previousApi = window.loopplaneDesktop;
    let statusHandler: ((event: unknown) => void) | null = null;
    window.loopplaneDesktop = {
      app: {
        status: async () => ({ ready: true }),
        shutdown: async () => ({ ok: true }),
        subscribeStatus: (handler: (event: unknown) => void) => {
          statusHandler = handler;
          return () => {
            statusHandler = null;
          };
        },
      },
    } as never;

    try {
      render(<App transport={stubTransport([])} />);
      act(() => {
        statusHandler?.({
          method: "runtime.state",
          params: {
            state: "failed",
            diagnostic: "The local runtime is incompatible.",
          },
        });
      });
      await waitFor(() =>
        expect(
          screen.getByRole("group", {
            name: "LoopPlane smoke runtime diagnostic",
          }),
        ).toHaveTextContent("The local runtime is incompatible."),
      );
      expect(screen.queryByText(/private|path|exception/i)).toBeNull();
    } finally {
      window.loopplaneDesktop = previousApi;
    }
  });

  it("shows unavailable when transport is missing", () => {
    render(<App transport={null} initialPhase="unavailable" />);
    expect(screen.getByRole("alert").textContent).toMatch(/unavailable/i);
    expect(screen.getByLabelText("LoopPlane smoke prompt")).toBeDisabled();
  });

  it("shows incompatible shell phase", () => {
    render(
      <App
        transport={stubTransport([])}
        initialPhase="incompatible"
      />,
    );
    expect(screen.getByRole("alert").textContent).toMatch(/incompatible/i);
  });

  it("disposes transport on unmount", () => {
    const dispose = vi.fn(async () => undefined);
    const transport = stubTransport([], { dispose });
    const { unmount } = render(<App transport={transport} />);
    unmount();
    expect(dispose).toHaveBeenCalled();
  });

  it("accepts generated shared capability fixtures", () => {
    const mcp: McpConfiguration = generatedCapabilityFixtures.mcp;
    const context: WorkspaceContext = generatedCapabilityFixtures.context;
    const schedule: ManagedSchedule = generatedCapabilityFixtures.schedule;
    const modelDefault: ModelDefault = generatedCapabilityFixtures.model_default;

    expect(mcp.transport).toBe("http");
    expect(context.workspace_label).toBe("docs-repo");
    expect(schedule.name).toBe("daily-notes");
    expect(schedule.instruction).toBe("refresh documentation notes");
    expect(modelDefault.model_id).toBe("model-a");
  });

  // Like SidecarTransport: the first run opens a session, release() drops it,
  // resume() reopens one. Each prompt is recorded with the session it reached.
  function conversations() {
    const prompts: string[] = [];
    let sessionCount = 0;
    let activeSessionId: string | null = null;
    // While set, a run streams its reply and then waits here before ending.
    let hold: Promise<void> | null = null;
    const holdNextRun = () => {
      let finish!: () => void;
      hold = new Promise<void>((resolve) => {
        finish = resolve;
      });
      return () => {
        hold = null;
        finish();
      };
    };
    const transport = {
      ...stubTransport([]),
      get activeSessionId() {
        return activeSessionId;
      },
      get activeSubscriptionId() {
        return activeSessionId ? `sub-${activeSessionId}` : null;
      },
      release: async () => {
        activeSessionId = null;
      },
      resume: async (sessionId: string) => {
        activeSessionId = sessionId;
      },
      run: async function* (prompt: string) {
        if (!activeSessionId) activeSessionId = `session-${++sessionCount}`;
        prompts.push(`${activeSessionId}:${prompt}`);
        yield {
          type: "assistant-output-increment",
          payload: { text: `reply to ${prompt}`, turn_index: 0 },
        } as RawEvent;
        if (hold) await hold;
        yield {
          type: "run-terminated",
          payload: { reason: "natural-completion", turns_taken: 1 },
        } as RawEvent;
      },
    } as unknown as SidecarTransport;
    const say = async (prompt: string) => {
      fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), {
        target: { value: prompt },
      });
      fireEvent.click(screen.getByText("Send"));
      await screen.findByText(`reply to ${prompt}`);
      await waitFor(() =>
        expect(screen.getByTestId("runtime-status")).toHaveTextContent(/finished/i),
      );
    };
    // One tab per conversation; the focused one drives it, with no banner.
    const expectTabs = (count: number) => {
      const tabs = screen.getAllByRole("tab");
      expect(tabs).toHaveLength(count);
      const driving = tabs.filter((tab) => tab.getAttribute("data-lease-owner") === "true");
      expect(driving).toHaveLength(1);
      expect(driving[0]).toHaveAttribute("aria-selected", "true");
      expect(screen.queryByText(/read-only/i)).toBeNull();
    };
    const click = async (element: HTMLElement) => {
      await act(async () => {
        fireEvent.click(element);
      });
    };
    const newSession = () => click(screen.getByLabelText("LoopPlane smoke new session"));
    // Two conversations: session-1 in the first tab, session-2 in the second.
    const startTwo = async () => {
      render(<App transport={transport} />);
      await say("first");
      await say("second");
      await newSession();
      await say("third");
      await say("fourth");
      expect(prompts).toEqual([
        "session-1:first",
        "session-1:second",
        "session-2:third",
        "session-2:fourth",
      ]);
    };
    return {
      transport,
      prompts,
      say,
      expectTabs,
      click,
      newSession,
      startTwo,
      holdNextRun,
    };
  }

  it("keeps one interactive pane per conversation across follow-ups and New session", async () => {
    const { say, expectTabs, newSession, prompts, transport } = conversations();
    render(<App transport={transport} />);
    await say("first");
    expectTabs(1);
    await say("second");
    expect(prompts).toEqual(["session-1:first", "session-1:second"]);
    expectTabs(1);

    await newSession();
    await say("third");
    expectTabs(2);
    await say("fourth");
    expect(prompts.slice(2)).toEqual(["session-2:third", "session-2:fourth"]);
    expectTabs(2);
  });

  it("starts another conversation after going back to the first one", async () => {
    const { say, expectTabs, click, newSession, startTwo, prompts } = conversations();
    await startTwo();
    await click(screen.getAllByRole("tab")[0]!);
    expectTabs(2);
    await newSession();
    await say("fifth");
    expect(prompts.at(-1)).toBe("session-3:fifth");
    expectTabs(3);
  });

  it("answers a follow-up in the first conversation after visiting the second", async () => {
    const { say, expectTabs, click, startTwo, prompts } = conversations();
    await startTwo();
    await click(screen.getAllByRole("tab")[0]!);
    await say("fifth");
    expect(prompts.at(-1)).toBe("session-1:fifth");
    expectTabs(2);
    await click(screen.getAllByRole("tab")[1]!);
    await say("sixth");
    expect(prompts.at(-1)).toBe("session-2:sixth");
    expectTabs(2);
  });

  it("continues the remaining conversation after closing the driving pane", async () => {
    const { say, expectTabs, click, startTwo, prompts } = conversations();
    await startTwo();
    const driving = screen
      .getAllByRole("tab")
      .find((tab) => tab.getAttribute("data-lease-owner") === "true")!;
    await click(
      within(driving.parentElement!).getByRole("button", { name: /close/i }),
    );
    await click(screen.getByRole("button", { name: "Release and close" }));
    expectTabs(1);
    await say("fifth");
    expect(prompts.at(-1)).toBe("session-1:fifth");
    expectTabs(1);
  });

  it("keeps the lease on the pane driving a run until it ends", async () => {
    const { say, expectTabs, click, startTwo, holdNextRun, prompts } = conversations();
    await startTwo();
    const finish = holdNextRun();
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), {
      target: { value: "long" },
    });
    fireEvent.click(screen.getByText("Send"));
    await screen.findByText("reply to long");

    // Another pane can be looked at but not driven while the run is on.
    await click(screen.getAllByRole("tab")[0]!);
    expect(screen.getAllByRole("tab")[1]).toHaveAttribute("data-lease-owner", "true");
    expect(screen.getAllByText(/read-only/i)).not.toHaveLength(0);
    await click(screen.getAllByRole("button", { name: "Take over" })[0]!);
    expect(screen.getAllByRole("tab")[1]).toHaveAttribute("data-lease-owner", "true");
    expect(await screen.findAllByText(/Busy: pane/)).not.toHaveLength(0);

    await act(async () => finish());
    await waitFor(() =>
      expect(screen.getByTestId("runtime-status")).toHaveTextContent(/finished/i),
    );
    expect(prompts.at(-1)).toBe("session-2:long");
    // Once it has ended, the conversation in front can be driven again.
    await say("after");
    expect(prompts.at(-1)).toBe("session-2:after");
    expectTabs(2);
  });

  it("accepts the generated shared web event fixture", async () => {
    const transport = stubTransport([
      generatedSessionEventFixtures.assistant_output_increment,
      generatedSessionEventFixtures.run_terminated,
    ]);
    render(<App transport={transport} />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "hello" } });
    fireEvent.click(screen.getByText("Send"));

    await waitFor(() =>
      expect(screen.getByText("generated hello")).toBeInTheDocument(),
    );
  });
});

describe("cost visibility (083 Wave 1)", () => {
  afterEach(() => {
    delete (window as { loopplaneDesktop?: unknown }).loopplaneDesktop;
  });

  function mockCost(result: unknown) {
    const get = vi.fn(async () => result);
    (window as { loopplaneDesktop?: unknown }).loopplaneDesktop = {
      cost: { get },
    };
    return get;
  }

  it("shows the priced session spend verbatim in the context strip", async () => {
    const get = mockCost({
      session: { status: "priced", usd: "0.123456" },
      monthly: { status: "available", usd: "12.50" },
    });
    render(<App transport={stubTransport([])} resumeSessionId="s-cost" />);
    await waitFor(() =>
      expect(screen.getByTestId("session-cost")).toHaveTextContent("$0.123456"),
    );
    expect(get).toHaveBeenCalledWith("s-cost");
  });

  it("renders an unpriced session as its own state, never as $0", async () => {
    mockCost({
      session: { status: "unpriced", usd: "0" },
      monthly: { status: "unavailable", usd: null },
    });
    render(<App transport={stubTransport([])} resumeSessionId="s-cost" />);
    await waitFor(() =>
      expect(screen.getByTestId("session-cost").textContent).toBeTruthy(),
    );
    expect(screen.getByTestId("session-cost").textContent).not.toContain("$");
  });

  it("clamps unknown cost payloads instead of rendering them", () => {
    expect(narrowCostPart({ status: "DROP TABLE", usd: "1" })).toBeNull();
    expect(narrowCostPart("garbage")).toBeNull();
    expect(narrowCostPart({ status: "priced", usd: 3 })).toEqual({
      status: "priced",
      usd: null,
    });
  });

  it("keeps the four session states textually distinct", () => {
    const t = (key: string) => key;
    const texts = [
      sessionCostStripText({ status: "priced", usd: "0" }, t),
      sessionCostStripText({ status: "partially_unpriced", usd: "0" }, t),
      sessionCostStripText({ status: "unpriced", usd: "0" }, t),
      sessionCostStripText({ status: "unavailable", usd: null }, t),
    ];
    expect(new Set(texts).size).toBe(4);
    expect(texts[2]).not.toContain("$");
  });

  it("labels the month-to-date line and its absence", () => {
    const t = (key: string) => key;
    expect(monthlyCostLineText({ status: "available", usd: "12.50" }, t)).toBe(
      "cost.monthly: $12.50",
    );
    expect(monthlyCostLineText({ status: "unavailable", usd: null }, t)).toBe(
      "cost.monthlyUnavailable",
    );
    expect(monthlyCostLineText(null, t)).toBeNull();
  });
});

describe("host commands (083 Wave 6)", () => {
  afterEach(() => {
    delete (window as { loopplaneDesktop?: unknown }).loopplaneDesktop;
  });

  it("answers a leading slash locally without starting a run", async () => {
    const execute = vi.fn(async () => ({ kind: "ok", text: "session: 0.25" }));
    (window as { loopplaneDesktop?: unknown }).loopplaneDesktop = {
      command: { execute },
    };
    const runSpy = vi.fn(async function* () {});
    const transport = {
      ...stubTransport([]),
      run: runSpy,
    } as unknown as SidecarTransport;
    render(<App transport={transport} resumeSessionId="s-cmd" />);
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), {
      target: { value: "/cost" },
    });
    fireEvent.click(screen.getByText("Send"));
    await waitFor(() =>
      expect(screen.getByText("session: 0.25")).toBeInTheDocument(),
    );
    expect(execute).toHaveBeenCalledWith("/cost", "s-cmd");
    expect(runSpy).not.toHaveBeenCalled();
    expect(screen.getByText("/cost")).toBeInTheDocument();
  });

  it("shows the command hint on a leading slash and none otherwise", () => {
    render(<App transport={stubTransport([])} />);
    const prompt = screen.getByLabelText("LoopPlane smoke prompt");
    fireEvent.change(prompt, { target: { value: "/" } });
    expect(screen.getByText(/\/cost/)).toBeInTheDocument();
    fireEvent.change(prompt, { target: { value: "hello" } });
    expect(screen.queryByText(/\/cost/)).toBeNull();
  });

  it("opens settings across the whole width beside the rail, with the open section marked", () => {
    render(<App transport={stubTransport([])} />);
    expect(screen.getByRole("complementary", { name: "Activity" })).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Conversations" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));

    expect(screen.queryByRole("complementary", { name: "Activity" })).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Conversations" })).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Open sessions" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Settings" })).toBeInTheDocument();
    const list = screen.getByRole("tablist", { name: "Settings categories" });
    // The desktop window has the provider and capability sections the web does not.
    expect(within(list).getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Model provider",
      "Capabilities",
      "Agent controls",
      "Memory",
      "Skills",
      "MCP",
      "Folder",
      "Schedules",
      "Model default",
    ]);
    expect(within(list).getByRole("tab", { selected: true })).toHaveTextContent("Capabilities");
  });

  it("goes from settings to the conversation list with the rail's list button", () => {
    render(<App transport={stubTransport([])} />);
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));

    fireEvent.click(screen.getByRole("button", { name: "Conversations" }));

    expect(screen.queryByRole("tablist", { name: "Settings categories" })).toBeNull();
    expect(screen.getByRole("complementary", { name: "Conversations" })).toBeInTheDocument();
  });
});

describe("zh-TW chrome (hard-coded English routed through t)", () => {
  beforeEach(() => {
    localStorage.setItem("loopplane-locale", "zh-TW");
  });
  afterEach(() => {
    localStorage.clear();
  });

  function renderZh(transport: SidecarTransport) {
    return render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
  }

  it("lists the inspection section's items in Chinese with Cost once and no raw value (#31, #77)", async () => {
    const previousApi = window.loopplaneDesktop;
    window.loopplaneDesktop = {
      inspection: {
        get: vi.fn().mockResolvedValue({
          skills: [],
          tools: [{ name: "grep", available: true }, { name: "read_file", available: true }],
          mcp: [],
          memory: [],
        }),
      },
      agentControls: {
        get: vi.fn().mockResolvedValue({
          default_mode: null,
          selectable_modes: [],
          active_run: null,
          last_accepted_run: { mode: "cancelled", state: "settled", planActive: false },
          budget: { tracking: "unavailable", pricing: "unknown" },
          actions: [],
          unavailable: false,
        }),
      },
      capabilities: {
        list: vi.fn().mockResolvedValue({
          capabilities: [{ id: "cost", label: "Cost", available: false, actions: [], status: "unavailable" }],
        }),
        invokeAction: vi.fn(),
      },
      cost: { get: vi.fn().mockResolvedValue({ session: { status: "unknown", usd: null }, monthly: { status: "unavailable", usd: null } }) },
    } as never;
    try {
      render(
        <DesktopI18nProvider>
          <App transport={stubTransport([])} resumeSessionId="session-1" />
        </DesktopI18nProvider>,
      );
      const foot = await screen.findByRole("region", { name: "檢視" });
      fireEvent.click(within(foot).getByRole("button", { name: "檢視" }));
      const labels = within(foot).getAllByRole("term").map((node) => node.textContent);
      expect(labels).toContain("工具");
      expect(within(foot).getByText("2 個可用")).toBeInTheDocument();
      // An unknown cost is not a row; it is counted with the other items the host cannot tell.
      expect(labels.filter((label) => /花費/.test(label ?? ""))).toEqual([]);
      expect(within(foot).getByRole("button", { name: /項無法取得/ })).toBeInTheDocument();
      expect(foot.textContent).not.toMatch(/cancelled|unknown|natural-completion|Unavailable/);
    } finally {
      window.loopplaneDesktop = previousApi;
    }
  });

  it("translates the empty state, the folder label and the settings view", async () => {
    renderZh(stubTransport([]));

    expect(await screen.findByText("開始一段對話")).toBeInTheDocument();
    expect(screen.getByText("尚未綁定資料夾", { selector: ".session-context-item" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/empty\.title|agentControls\./);

    fireEvent.click(screen.getByRole("button", { name: "設定" }));
    expect(screen.getByRole("heading", { name: "設定" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /回到對話/ })).toBeInTheDocument();
    expect(screen.getByRole("tablist", { name: "設定分類" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "功能" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "代理控制" }));
    expect(
      await screen.findByText("請先開始或開啟對話以檢視代理控制。"),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/agentControls\./);
  });

  it("words the agent controls with no conversation open in English without session or workspace", async () => {
    localStorage.setItem("loopplane-locale", "en");
    renderZh(stubTransport([]));

    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("tab", { name: "Agent controls" }));
    expect(
      await screen.findByText("Start or open a conversation to view agent controls."),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\b(session|workspace|project)s?\b/i);
  });

  it("translates the delete-session dialog", async () => {
    const transport = stubTransport([], {
      listSessions: async () => [{ session_id: "s1", title: "Fix the CI failure" }],
    } as never);
    renderZh(transport);

    fireEvent.click(await screen.findByRole("button", { name: "刪除這個對話" }));
    const dialog = screen.getByRole("dialog", { name: "確認刪除" });
    expect(
      within(dialog).getByText("要刪除這個對話嗎？它的歷史紀錄將會被移除。"),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "取消" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "確認刪除" })).toBeInTheDocument();
  });

  it("forgets what this device noted about a conversation once it is deleted", async () => {
    localStorage.setItem(
      "loopplane-conversation-notes",
      JSON.stringify({ s1: { state: "completed" }, s2: { state: "failed" } }),
    );
    const deleteSession = vi.fn(async () => undefined);
    const transport = stubTransport([], {
      listSessions: async () => [
        { session_id: "s1", title: "Fix the CI failure" },
        { session_id: "s2", title: "Other" },
      ],
      deleteSession,
    } as never);
    renderZh(transport);

    fireEvent.click((await screen.findAllByRole("button", { name: "刪除這個對話" }))[0]!);
    const dialog = screen.getByRole("dialog", { name: "確認刪除" });
    fireEvent.click(within(dialog).getByRole("button", { name: "確認刪除" }));

    await waitFor(() => expect(deleteSession).toHaveBeenCalledWith("s1", true));
    await waitFor(() =>
      expect(Object.keys(JSON.parse(localStorage.getItem("loopplane-conversation-notes") ?? "{}"))).toEqual(["s2"]),
    );
  });

  describe("a delete that fails", () => {
    const BODY = "要刪除這個對話嗎？它的歷史紀錄將會被移除。";
    const IN_USE = "這個對話的檔案還在被其他程式使用。請稍後再試一次。";
    const FAILED = "無法刪除這個對話。";
    // How the app shell's error looks once it has crossed into this window.
    const refused = (reason: string) =>
      new Error(`Error invoking remote method 'lp:session:delete': Error: ${reason}`);

    async function openDialog(deleteSession: () => Promise<unknown>) {
      const listSessions = vi.fn(async () => [
        { session_id: "s1", title: "Fix the CI failure" },
        { session_id: "s2", title: "Other" },
      ]);
      renderZh(stubTransport([], { listSessions, deleteSession } as never));
      await pick(0);
      return { listSessions };
    }
    const pick = async (index: number) =>
      fireEvent.click((await screen.findAllByRole("button", { name: "刪除這個對話" }))[index]!);
    const dialog = () => screen.getByRole("dialog", { name: "確認刪除" });
    const confirm = () => within(dialog()).getByRole("button", { name: "確認刪除" });

    it.each([
      ["desktop.error.files_in_use", IN_USE],
      ["desktop.error.unavailable", FAILED],
      ["C:\\private\\result.txt", FAILED],
    ])("says why in place of the question (%s)", async (reason, text) => {
      await openDialog(vi.fn().mockRejectedValue(refused(reason)));
      const sentence = within(dialog()).getByText(BODY);
      expect(sentence).toHaveAttribute("aria-live", "polite");

      fireEvent.click(confirm());

      // The same paragraph, or a screen reader would not announce it.
      await waitFor(() => expect(sentence).toHaveTextContent(text));
      expect(dialog().querySelectorAll("p")).toHaveLength(1);
      expect(dialog()).not.toHaveTextContent(reason);
      expect(within(dialog()).getByRole("button", { name: "取消" })).toBeEnabled();
      expect(confirm()).toBeEnabled();
    });

    it("tries again, once at a time, and closes when it worked", async () => {
      let finish: (value?: unknown) => void = () => undefined;
      const deleteSession = vi
        .fn()
        .mockRejectedValueOnce(refused("desktop.error.files_in_use"))
        .mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
      const { listSessions } = await openDialog(deleteSession);
      fireEvent.click(confirm());
      await within(dialog()).findByText(IN_USE);
      const listed = listSessions.mock.calls.length;

      fireEvent.click(confirm());
      expect(confirm()).toBeDisabled();
      expect(within(dialog()).getByText(BODY)).toBeInTheDocument();
      fireEvent.click(confirm());
      expect(deleteSession).toHaveBeenCalledTimes(2);

      await act(async () => finish());
      expect(screen.queryByRole("dialog", { name: "確認刪除" })).toBeNull();
      expect(listSessions.mock.calls.length).toBeGreaterThan(listed);
    });

    it("forgets the reason when the dialog closes or another conversation is picked", async () => {
      await openDialog(vi.fn().mockRejectedValue(refused("desktop.error.files_in_use")));
      fireEvent.click(confirm());
      await within(dialog()).findByText(IN_USE);

      await pick(1);
      expect(dialog()).toHaveTextContent(BODY);

      fireEvent.click(confirm());
      await within(dialog()).findByText(IN_USE);
      fireEvent.click(within(dialog()).getByRole("button", { name: "取消" }));
      await pick(1);
      expect(dialog()).toHaveTextContent(BODY);
    });

    it("does not show a late reason for the conversation picked meanwhile", async () => {
      let fail: (reason: Error) => void = () => undefined;
      await openDialog(vi.fn(() => new Promise((_resolve, reject) => (fail = reject))));
      fireEvent.click(confirm());
      await pick(1);
      // The app sends one delete at a time.
      expect(confirm()).toBeDisabled();

      await act(async () => fail(refused("desktop.error.files_in_use")));

      expect(dialog()).toHaveTextContent(BODY);
      expect(confirm()).toBeEnabled();
    });

    it("keeps the conversation open that was picked while another one was deleted", async () => {
      let finish: () => void = () => undefined;
      const transport = stubTransport([], {
        listSessions: async () => [
          { session_id: "s1", title: "Fix the CI failure" },
          { session_id: "s2", title: "Other" },
        ],
        deleteSession: () => new Promise<void>((resolve) => (finish = resolve)),
        resume: async () => undefined,
        sessionHistory: async () => ({ entries: [] }),
      } as never);
      render(
        <DesktopI18nProvider>
          <App transport={transport} resumeSessionId="s1" />
        </DesktopI18nProvider>,
      );
      await pick(0);
      fireEvent.click(confirm());
      fireEvent.click(within(dialog()).getByRole("button", { name: "取消" }));
      const other = screen.getByRole("button", { name: /^Other/ });
      fireEvent.click(other);
      await waitFor(() => expect(other).toHaveAttribute("aria-current", "true"));

      await act(async () => finish());

      expect(other).toHaveAttribute("aria-current", "true");
    });
  });

  it("words a failed run in plain language and never shows an unknown reason raw", async () => {
    const stopped = (reason: string) =>
      stubTransport([
        { type: "run-terminated", payload: { reason, turns_taken: 1 } } as RawEvent,
      ]);
    const status = () => screen.getByTestId("runtime-status");
    const say = async () => {
      fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), {
        target: { value: "go" },
      });
      fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    };

    const zh = renderZh(stopped("unrecoverable-error"));
    await say();
    await waitFor(() => expect(status()).toHaveTextContent("因錯誤而停止"));
    expect(status()).not.toHaveTextContent("unrecoverable-error");
    zh.unmount();

    localStorage.setItem("loopplane-locale", "en");
    const en = renderZh(stopped("unrecoverable-error"));
    await say();
    await waitFor(() =>
      expect(status()).toHaveTextContent("Stopped because of an error"),
    );
    en.unmount();

    localStorage.setItem("loopplane-locale", "zh-TW");
    renderZh(stopped("brand-new-reason"));
    await say();
    await waitFor(() => expect(status()).toHaveTextContent("失敗"));
    // A reason this window cannot word is not shown raw, to the eye or to a screen reader.
    expect(status()).not.toHaveTextContent("brand-new-reason");
    expect(status().querySelector("[role=status]")!.getAttribute("aria-label")).not.toContain("brand-new-reason");
  });

  it.each([
    ["turn-budget-exhausted", "limited"],
    ["budget-exceeded", "limited"],
    ["cancelled", "stopped"],
    ["unrecoverable-error", "failed"],
    ["natural-completion", "completed"],
    // "Failed" here as in the activity column and the conversation list (#86).
    ["brand-new-reason", "failed"],
  ] as const)("marks a run that ended with %s as %s on the status chip, and words its label", async (reason, ending) => {
    renderZh(stubTransport([{ type: "run-terminated", payload: { reason, turns_taken: 1 } } as RawEvent]));
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));

    const chip = await screen.findByTestId("runtime-status");
    await waitFor(() => expect(chip).toHaveAttribute("data-ending", ending));
    expect(chip.querySelector("[role=status]")!.getAttribute("aria-label")).not.toContain(reason);
  });
});

describe("workspace tool approval, docked (095 T028, #76)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  function approvalRun(toolName: string, input: Record<string, unknown>): RawEvent[] {
    return [
      {
        type: "tool-call-started",
        payload: { call_id: "call-1", tool_name: toolName, input },
      } as RawEvent,
      {
        type: "approval-requested",
        // The runtime's summary is cut short; the block must not depend on it.
        payload: { request_id: "approval-1", call_id: "call-1", tool_name: toolName, input_summary: "path='x'" },
      } as RawEvent,
    ];
  }

  async function openBlock(events: RawEvent[]) {
    render(
      <DesktopI18nProvider>
        <App transport={stubTransport(events)} />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    return within(await screen.findByTestId("approval"));
  }

  function before(a: HTMLElement, b: HTMLElement) {
    return Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  }

  it("sits at the top of the activity column, not over the conversation", async () => {
    await openBlock(approvalRun("write_file", { content: "hello world", path: "notes/new.txt" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("complementary", { name: "Activity" })).toContainElement(screen.getByTestId("approval"));
  });

  it("reads tool, file and change first, then offers allow and deny, and Stop run", async () => {
    const dialog = await openBlock(
      approvalRun("write_file", { content: "hello world", path: "notes/new.txt" }),
    );

    const tool = dialog.getByText("write_file");
    const file = dialog.getByText("notes/new.txt");
    const change = dialog.getByRole("group", { name: "Change" });
    expect(dialog.getByText("File")).toBeInTheDocument();
    expect(change).toHaveTextContent("+ hello world");
    expect(dialog.getByText("+1 −0 lines")).toBeInTheDocument();

    const buttons = dialog.getAllByRole("button");
    expect(buttons.map((button) => button.textContent)).toEqual(["Allow", "Deny", "Stop run"]);
    // U2: tool, file and change come before the buttons, in that order.
    expect(before(tool, file)).toBe(true);
    expect(before(file, change)).toBe(true);
    expect(before(change, buttons[0]!)).toBe(true);
  });

  it("shows the replaced lines and the replacing lines of an edit as a diff", async () => {
    const dialog = await openBlock(
      approvalRun("edit_file", { path: "src/a.txt", old_string: "old line", new_string: "new line" }),
    );

    const change = dialog.getByRole("group", { name: "Change" });
    expect(Array.from(change.children).map((line) => line.textContent)).toEqual(["- old line", "+ new line"]);
    expect(before(dialog.getByText("src/a.txt"), change)).toBe(true);
    expect(dialog.queryByText(/Allow for this conversation/)).toBeNull();
  });

  it("bounds long content and states how much is hidden", async () => {
    const dialog = await openBlock(
      approvalRun("write_file", { path: "big.txt", content: "a".repeat(25_000) }),
    );

    expect(dialog.getByText(/5000 more characters not shown/)).toBeInTheDocument();
  });

  it("opens with focus on Deny, so Enter on a fresh block does not approve a write", async () => {
    const answerApproval = vi.fn();
    render(
      <DesktopI18nProvider>
        <App
          transport={stubTransport(
            approvalRun("write_file", { content: "hello world", path: "notes/new.txt" }),
            { answerApproval },
          )}
        />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    const dialog = within(await screen.findByTestId("approval"));
    const deny = dialog.getByRole("button", { name: "Deny" });
    const allow = dialog.getByRole("button", { name: "Allow" });

    await waitFor(() => expect(document.activeElement).toBe(deny));

    // Allow stays reachable by keyboard.
    allow.focus();
    expect(document.activeElement).toBe(allow);
    expect(screen.getByTestId("approval").contains(document.activeElement)).toBe(true);
    deny.focus();

    // jsdom does not turn Enter into a click, so do what a browser does for a button.
    const enter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    if (document.activeElement!.dispatchEvent(enter)) (document.activeElement as HTMLElement).click();

    expect(answerApproval).toHaveBeenCalledTimes(1);
    expect(answerApproval).toHaveBeenCalledWith("approval-1", false);
  });

  it("labels the change in zh-TW", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const dialog = await openBlock(
      approvalRun("edit_file", { path: "src/a.txt", old_string: "old line", new_string: "new line" }),
    );

    expect(dialog.getByText("檔案")).toBeInTheDocument();
    expect(dialog.getByText("+1 −1 行")).toBeInTheDocument();
    expect(dialog.getByRole("group", { name: "變更" })).toBeInTheDocument();
    expect(dialog.getAllByRole("button").map((button) => button.textContent)).toEqual(["允許", "拒絕", "停止執行"]);
  });

  it("offers Allow for this conversation for a tool whose answer is remembered, in the glossary's words", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const dialog = await openBlock(approvalRun("web_fetch", { url: "https://example.com" }));

    expect(dialog.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "允許",
      "這個對話都允許",
      "拒絕",
      "停止執行",
    ]);
  });
});

describe("workspace tool step outcomes (095 T029)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  // The text the runtime records for a write the person refused: the workspace rules word it with the
  // tool name in quotes (src/loopplane/governance/rule_dsl.py), and the window receives it so.
  const DENIED_WRITE = "'write_file' denied by reviewer";
  const started = (callId: string, toolName: string, path: string): RawEvent =>
    ({ type: "tool-call-started", payload: { call_id: callId, tool_name: toolName, input: { path } } }) as RawEvent;
  const completed = (callId: string, error?: { category: string; reason: string }): RawEvent =>
    ({
      type: "tool-call-completed",
      payload: error
        ? { call_id: callId, outcome: "failure", outputs: [], error, duration_seconds: 0 }
        : { call_id: callId, outcome: "success", outputs: [{ kind: "text", text: "ok" }], duration_seconds: 0 },
    }) as RawEvent;

  /** One run with five steps; the write waits for the person's answer before the runtime reports it. */
  async function runFiveOutcomes() {
    let answered!: () => void;
    const answer = new Promise<void>((resolve) => {
      answered = resolve;
    });
    const transport = stubTransport([], { answerApproval: () => answered() });
    (transport as unknown as { run: () => AsyncGenerator<RawEvent> }).run = async function* () {
      yield started("c-read", "read_file", "notes/a.txt");
      yield completed("c-read");
      yield started("c-out", "read_file", "../outside.txt");
      // Exactly what the runtime emits for a path outside the bound folder
      // (shots/095-us1/run/outside-en-light/model-tool-results.jsonl).
      yield completed("c-out", { category: "validation", reason: "path resolves outside the working scope" });
      yield started("c-miss", "read_file", "missing.txt");
      yield completed("c-miss", { category: "validation", reason: "cannot read missing.txt: no such file or directory" });
      yield started("c-write", "write_file", "notes/new.txt");
      yield {
        type: "approval-requested",
        payload: { request_id: "approval-1", call_id: "c-write", tool_name: "write_file", input_summary: "" },
      } as RawEvent;
      await answer;
      yield completed("c-write", { category: "policy-denial", reason: DENIED_WRITE });
      // What the runtime records for a step whose reviewer went away while it waited.
      yield started("c-stop", "read_file", "slow.txt");
      yield completed("c-stop", { category: "policy-denial", reason: "reviewer disconnected" });
      yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 2 } } as RawEvent;
    };
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    fireEvent.click(within(await screen.findByTestId("approval")).getByRole("button", { name: /Deny|拒絕/ }));
    await waitFor(() => expect(screen.queryByTestId("approval")).toBeNull());
    await waitFor(() => expect(screen.getAllByTestId("tool-card")).toHaveLength(5));
    await waitFor(() =>
      expect(screen.getAllByTestId("tool-card").map((card) => card.querySelector(".tool-status")?.getAttribute("data-state"))).not.toContain("running"),
    );
    return screen.getAllByTestId("tool-card");
  }

  function statusOf(card: HTMLElement) {
    return card.querySelector(".tool-status-text")?.textContent;
  }

  it("shows each step's tool, its target and five distinct outcomes (096)", async () => {
    const [read, outside, missing, write, stopped] = await runFiveOutcomes();

    expect(statusOf(read!)).toBe("Completed");
    expect(statusOf(outside!)).toBe("Refused: outside the folder");
    expect(statusOf(missing!)).toBe("File or folder not found");
    expect(statusOf(write!)).toBe("Refused by you");
    expect(statusOf(stopped!)).toBe("Cancelled");

    const targets: Array<[HTMLElement, string, string]> = [
      [read!, "read_file", "notes/a.txt"],
      [outside!, "read_file", "../outside.txt"],
      [missing!, "read_file", "missing.txt"],
      [write!, "write_file", "notes/new.txt"],
      [stopped!, "read_file", "slow.txt"],
    ];
    for (const [card, tool, path] of targets) {
      expect(within(card).getByText(tool, { selector: ".tool-name" })).toBeInTheDocument();
      // The target is on the entry itself, and again in its opened input.
      expect(within(card).getByText(path, { selector: ".tool-target" })).toBeInTheDocument();
      fireEvent.click(within(card).getByRole("button", { expanded: false }));
      expect(within(card).getByText(path, { selector: "dd" })).toBeInTheDocument();
    }
  });

  it("shows the reasons in English as the runtime wrote them, but words the one that names a reviewer (#33)", async () => {
    const [, outside, missing, write, stopped] = await runFiveOutcomes();

    const reasons = [outside!, missing!, write!, stopped!].map((card) => {
      fireEvent.click(within(card).getByRole("button", { expanded: false }));
      return card.querySelector(".tool-reason")?.textContent;
    });
    expect(reasons).toEqual([
      "path resolves outside the working scope",
      "cannot read missing.txt: no such file or directory",
      DENIED_WRITE,
      "Cancelled while waiting for your answer.",
    ]);
  });

  it("words the five outcomes and their reasons in zh-TW (096)", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const [read, outside, missing, write, stopped] = await runFiveOutcomes();

    expect([read!, outside!, missing!, write!, stopped!].map(statusOf)).toEqual([
      "已完成",
      "已拒絕：超出資料夾範圍",
      "找不到檔案或資料夾",
      "你已拒絕",
      "已取消",
    ]);
    const reasons = [outside!, missing!, write!, stopped!].map((card) => {
      fireEvent.click(within(card).getByRole("button", { expanded: false }));
      return card.querySelector(".tool-reason")?.textContent;
    });
    // The file name stays as written inside the Chinese sentence.
    expect(reasons).toEqual([
      "路徑超出已綁定資料夾的範圍。",
      "無法讀取 missing.txt：找不到這個檔案或資料夾。",
      "你已拒絕這個操作。",
      "等待你回應時已取消。",
    ]);
  });

  it("shows an opened refused, failed or cancelled row's reason once, with no English sentence under 結果 in zh-TW (096 FR-005, FR-006)", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const [read, outside, missing, write, stopped] = await runFiveOutcomes();

    for (const card of [read!, outside!, missing!, write!, stopped!]) {
      fireEvent.click(within(card).getByRole("button", { expanded: false }));
    }

    expect(within(outside!).getByText("路徑超出已綁定資料夾的範圍。")).toBeInTheDocument();
    expect(outside!.textContent).not.toContain("path resolves outside the working scope");
    expect(missing!.textContent).not.toContain("cannot read missing.txt: no such file or directory");
    expect(write!.textContent).not.toContain("denied by reviewer");
    expect(stopped!.textContent).not.toContain("reviewer disconnected");
    for (const card of [outside!, missing!, write!, stopped!]) {
      expect(within(card).queryByText("結果")).toBeNull();
    }
    // A completed step keeps its recorded result.
    expect(within(read!).getByText("結果")).toBeInTheDocument();
    expect(within(read!).getByText("ok")).toBeInTheDocument();
  });

  it("shows an opened refused row's English sentence once, as the reason line, in English (096)", async () => {
    const [, outside] = await runFiveOutcomes();
    fireEvent.click(within(outside!).getByRole("button", { expanded: false }));

    expect(within(outside!).getAllByText("path resolves outside the working scope")).toHaveLength(1);
    expect(within(outside!).queryByText("Result")).toBeNull();
  });

  it("shows the same words when the recorded results are replayed as a reopened conversation (FR-004)", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const live = (await runFiveOutcomes()).map(statusOf);
    cleanup();

    // No Deny click and no Stop in this window: the words come from the records alone.
    const transport = stubTransport([
      started("c-read", "read_file", "notes/a.txt"),
      completed("c-read"),
      started("c-out", "read_file", "../outside.txt"),
      completed("c-out", { category: "validation", reason: "path resolves outside the working scope" }),
      started("c-miss", "read_file", "missing.txt"),
      completed("c-miss", { category: "validation", reason: "cannot read missing.txt: no such file or directory" }),
      started("c-write", "write_file", "notes/new.txt"),
      completed("c-write", { category: "policy-denial", reason: DENIED_WRITE }),
      started("c-stop", "read_file", "slow.txt"),
      completed("c-stop", { category: "policy-denial", reason: "reviewer disconnected" }),
      { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 2 } } as RawEvent,
    ]);
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    await waitFor(() => expect(screen.getAllByTestId("tool-card")).toHaveLength(5));

    expect(screen.getAllByTestId("tool-card").map(statusOf)).toEqual(live);
    expect(live).toEqual(["已完成", "已拒絕：超出資料夾範圍", "找不到檔案或資料夾", "你已拒絕", "已取消"]);
  });
});

describe("a write cancelled while its approval dialog is open (096 FR-002)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  async function stopWithDialogOpen() {
    let stopped!: () => void;
    const gate = new Promise<void>((resolve) => {
      stopped = resolve;
    });
    const cancel = vi.fn(() => stopped());
    const transport = stubTransport([], { cancel });
    (transport as unknown as { run: () => AsyncGenerator<RawEvent> }).run = async function* () {
      yield {
        type: "tool-call-started",
        payload: { call_id: "c-write", tool_name: "write_file", input: { path: "notes/new.txt", content: "x" } },
      } as RawEvent;
      yield {
        type: "approval-requested",
        payload: { request_id: "approval-1", call_id: "c-write", tool_name: "write_file", input_summary: "" },
      } as RawEvent;
      // The run ends on Stop before the runtime reports a result for the write.
      await gate;
    };
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    const dialog = within(await screen.findByTestId("approval"));
    fireEvent.click(dialog.getByRole("button", { name: /Stop run|停止執行/ }));
    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("approval")).toBeNull());
    return screen.getByTestId("tool-card");
  }

  it("shows Cancelled, not Failed", async () => {
    const card = await stopWithDialogOpen();

    expect(card.querySelector(".tool-status-text")?.textContent).toBe("Cancelled");
  });

  it("shows 已取消 in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const card = await stopWithDialogOpen();

    expect(card.querySelector(".tool-status-text")?.textContent).toBe("已取消");
  });

  it("keeps a step that is still running, in a run nobody stopped, as running", async () => {
    const transport = stubTransport([]);
    (transport as unknown as { run: () => AsyncGenerator<RawEvent> }).run = async function* () {
      yield {
        type: "tool-call-started",
        payload: { call_id: "c1", tool_name: "read_file", input: { path: "a.txt" } },
      } as RawEvent;
      await new Promise<void>(() => undefined);
    };
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));

    expect((await screen.findByTestId("tool-card")).querySelector(".tool-status-text")?.textContent).toBe("running");
  });

  it("shows Cancelled for a step left open by a run that ended without Stop (#86)", async () => {
    render(
      <DesktopI18nProvider>
        <App
          transport={stubTransport([
            { type: "tool-call-started", payload: { call_id: "c1", tool_name: "read_file", input: { path: "a.txt" } } } as RawEvent,
            { type: "run-terminated", payload: { reason: "unrecoverable-error", turns_taken: 1 } } as RawEvent,
          ])}
        />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));

    const card = await screen.findByTestId("tool-card");
    await waitFor(() => expect(card).toHaveAttribute("data-state", "interrupted"));
    expect(card.querySelector(".tool-status-text")?.textContent).toBe("Cancelled");
  });
});

describe("no-folder line above the composer (095 T032)", () => {
  const STATEMENT_EN = "File tools are off. Bind a folder so I can read and change the files in it.";
  const STATEMENT_ZH = "檔案工具已關閉。綁定資料夾後，我才能讀取和修改裡面的檔案。";
  const bound = {
    id: "w1",
    label: "loopplane",
    availability: "available",
    actions: [],
  };

  afterEach(() => {
    localStorage.clear();
  });

  function renderWith(transport: SidecarTransport) {
    return render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
  }

  /** The line is a sibling directly before the composer form, not a child of it. */
  function lineBeforeComposer() {
    const line = screen.getByTestId("no-folder-line");
    const composer = line.nextElementSibling;
    expect(composer).toBe(document.querySelector("form.composer"));
    return line;
  }

  it("states that file tools are off and offers the bind action, in English", async () => {
    renderWith(stubTransport([]));

    const line = await screen.findByTestId("no-folder-line");
    expect(within(line).getByText(STATEMENT_EN)).toBeInTheDocument();
    expect(within(line).getByRole("button", { name: "Bind a folder" })).toBeInTheDocument();
    // A new conversation says it under its one line; the strip above the composer is for later.
    expect(line.closest(".empty-state")).not.toBeNull();
    expect(line).toHaveAttribute("role");
  });

  it("sits directly above the composer once the conversation has a message", async () => {
    renderWith(stubTransport([{ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } }]));

    fireEvent.change(await screen.findByLabelText("LoopPlane smoke prompt"), { target: { value: "hello" } });
    fireEvent.click(screen.getByText("Send"));

    await waitFor(() => expect(document.querySelector(".empty-state")).toBeNull());
    expect(lineBeforeComposer()).toBe(screen.getByTestId("no-folder-line"));
  });

  it("states that file tools are off and offers the bind action, in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    renderWith(stubTransport([]));

    const line = await screen.findByTestId("no-folder-line");
    expect(within(line).getByText(STATEMENT_ZH)).toBeInTheDocument();
    expect(within(line).getByRole("button", { name: "綁定資料夾" })).toBeInTheDocument();
    expect(line.textContent).not.toMatch(/composer\./);
  });

  it("is absent when a folder is bound", async () => {
    const listWorkspaces = vi.fn(async () => [bound]);
    renderWith(stubTransport([], { listWorkspaces } as never));

    await waitFor(() =>
      expect(screen.getByText("⌂ loopplane", { selector: ".session-context-item" })).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("no-folder-line")).not.toBeInTheDocument();
    expect(screen.queryByText(STATEMENT_EN)).not.toBeInTheDocument();
  });

  it("starts the same bind flow as the sidebar action", async () => {
    const chooseAndBindWorkspace = vi.fn(async () => undefined);
    renderWith(stubTransport([], { chooseAndBindWorkspace } as never));

    const line = await screen.findByTestId("no-folder-line");
    fireEvent.click(within(line).getByRole("button", { name: "Bind a folder" }));

    expect(chooseAndBindWorkspace).toHaveBeenCalledTimes(1);
  });
});

describe("bound folder that can no longer be used (095 T035, FR-006)", () => {
  const bound = { id: "w1", label: "loopplane", availability: "available", actions: [] };
  // What the sidecar answers when the folder was removed after binding: an
  // ordinary failed tool step, the same as for one missing file.
  const failedRead: RawEvent[] = [
    { type: "tool-call-started", payload: { call_id: "c1", tool_name: "read_file", inputs: {} } },
    {
      type: "tool-call-completed",
      payload: {
        call_id: "c1",
        outcome: "failure",
        outputs: [],
        error: { category: "execution", reason: "cannot read notes.txt: no such file or directory" },
      },
    },
    { type: "assistant-output-increment", payload: { text: "could not read it", turn_index: 0 } },
    { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 2 } },
  ];

  afterEach(() => {
    localStorage.clear();
  });

  function renderWith(transport: SidecarTransport) {
    return render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
  }

  async function sendPrompt(text: string) {
    await waitFor(() =>
      expect(screen.getByText("⌂ loopplane", { selector: ".session-context-item" })).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
    fireEvent.submit(document.querySelector("form.composer")!);
  }

  it("names the folder and says it cannot be used after a failed tool step, in English", async () => {
    const revalidateWorkspace = vi.fn(async () => {
      throw new Error("desktop.error.not_found");
    });
    renderWith(
      stubTransport(failedRead, {
        listWorkspaces: async () => [bound],
        revalidateWorkspace,
      } as never),
    );
    await sendPrompt("What does notes.txt say?");

    const line = await screen.findByTestId("folder-unavailable-line");
    expect(line).toHaveTextContent(
      "The folder “loopplane” can no longer be used, so file tools are off. Relink it to turn them back on.",
    );
    expect(within(line).getByRole("button", { name: "Relink folder" })).toBeInTheDocument();
    expect(revalidateWorkspace).toHaveBeenCalledWith("w1");
    expect(screen.queryByTestId("no-folder-line")).not.toBeInTheDocument();
  });

  it("names the folder and says it cannot be used, in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    renderWith(
      stubTransport(failedRead, {
        listWorkspaces: async () => [bound],
        revalidateWorkspace: async () => {
          throw new Error("desktop.error.not_found");
        },
      } as never),
    );
    await sendPrompt("notes.txt 寫什麼?");

    const line = await screen.findByTestId("folder-unavailable-line");
    expect(line).toHaveTextContent("資料夾「loopplane」已無法使用，所以檔案工具已關閉。重新連結後即可再次開啟。");
    expect(within(line).getByRole("button", { name: "重新連結資料夾" })).toBeInTheDocument();
    expect(line.textContent).not.toMatch(/composer\./);
  });

  it("shows nothing when the folder still checks out (one missing file only)", async () => {
    const revalidateWorkspace = vi.fn(async () => ({ workspace: bound }));
    renderWith(
      stubTransport(failedRead, {
        listWorkspaces: async () => [bound],
        revalidateWorkspace,
      } as never),
    );
    await sendPrompt("What does notes.txt say?");

    await waitFor(() => expect(revalidateWorkspace).toHaveBeenCalledWith("w1"));
    await waitFor(() => expect(screen.getByText("could not read it")).toBeInTheDocument());
    expect(screen.queryByTestId("folder-unavailable-line")).not.toBeInTheDocument();
  });

  it("still answers a plain message when opening the conversation with the folder is refused", async () => {
    // A follow-up run reopens the conversation with the selected workspace, and
    // the sidecar refuses that open when the folder is gone. The message is
    // then sent once more without the folder, so it still gets a reply.
    const calls: Array<string | undefined> = [];
    const run = vi.fn(async function* (_prompt: string, options: { workspaceId?: string } = {}) {
      calls.push(options.workspaceId);
      if (options.workspaceId) throw new Error("desktop.error.not_found");
      yield { type: "assistant-output-increment", payload: { text: "plain reply", turn_index: 0 } } as RawEvent;
      yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
    });
    renderWith(
      stubTransport([], {
        run,
        listWorkspaces: async () => [bound],
        revalidateWorkspace: async () => {
          throw new Error("desktop.error.not_found");
        },
      } as never),
    );
    await sendPrompt("hello");

    await waitFor(() => expect(screen.getByText("plain reply")).toBeInTheDocument());
    expect(calls).toEqual(["w1", undefined]);
    expect(screen.getAllByText("hello")).toHaveLength(1);
    expect(await screen.findByTestId("folder-unavailable-line")).toHaveTextContent("loopplane");

    // The next message goes without the folder straight away.
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "again" } });
    fireEvent.submit(document.querySelector("form.composer")!);
    await waitFor(() => expect(calls).toEqual(["w1", undefined, undefined]));
  });
});

describe("Stop run inside the docked approval and question (095 US5, #76)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  const REQUESTS = {
    approval: {
      testId: "approval",
      event: {
        type: "approval-requested",
        payload: { request_id: "approval-1", call_id: "call-1", tool_name: "write_file", input_summary: "path='x'" },
      } as RawEvent,
    },
    question: {
      testId: "question",
      event: {
        type: "question-asked",
        payload: { request_id: "question-1", questions: [{ text: "Pick one", options: ["A", "B"] }] },
      } as RawEvent,
    },
  };

  /** A run that waits on the person; cancelling ends it the way the sidecar does. */
  async function openDialog(kind: keyof typeof REQUESTS) {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const cancel = vi.fn(() => release());
    const answerApproval = vi.fn();
    const answerQuestion = vi.fn();
    const transport = stubTransport([], { cancel, answerApproval, answerQuestion });
    (transport as unknown as { run: () => AsyncGenerator<RawEvent> }).run = async function* () {
      yield REQUESTS[kind].event;
      await gate;
      yield { type: "run-terminated", payload: { reason: "cancelled", turns_taken: 1 } } as RawEvent;
    };
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    const dialog = await screen.findByTestId(REQUESTS[kind].testId);
    return { dialog, cancel, answerApproval, answerQuestion };
  }

  it.each([
    ["approval", "en", "Stop run"],
    ["approval", "zh-TW", "停止執行"],
    ["question", "en", "Stop run"],
    ["question", "zh-TW", "停止執行"],
  ] as const)("offers the %s block's Stop run in %s, last in its button row", async (kind, locale, text) => {
    localStorage.setItem("loopplane-locale", locale);
    const { dialog } = await openDialog(kind);

    const stop = within(dialog).getByRole("button", { name: text });
    expect(stop.textContent).toBe(text);
    expect(stop.getAttribute("type")).toBe("button");
    const row = dialog.querySelector(".dock-actions")!;
    expect(row.lastElementChild).toBe(stop);
    expect(row.children.length).toBeGreaterThan(1);
  });

  it.each(["approval", "question"] as const)(
    "cancels the run from the %s block without answering it",
    async (kind) => {
      const { dialog, cancel, answerApproval, answerQuestion } = await openDialog(kind);

      fireEvent.click(within(dialog).getByRole("button", { name: /Stop run|停止執行/ }));

      expect(cancel).toHaveBeenCalledTimes(1);
      expect(answerApproval).not.toHaveBeenCalled();
      expect(answerQuestion).not.toHaveBeenCalled();
      await waitFor(() => expect(screen.queryByTestId(REQUESTS[kind].testId)).toBeNull());
      await waitFor(() => expect(screen.getByTestId("runtime-status").textContent).toMatch(/Cancelled/));
      // Idle again: the next message can be sent.
      expect(screen.getByLabelText("LoopPlane smoke prompt")).toBeEnabled();
      expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
      expect(screen.getByRole("button", { name: "LoopPlane smoke submit" })).toBeInTheDocument();
    },
  );

  it("keeps a question closed with Escape waiting on screen, and answers it once reopened (#21)", async () => {
    const { dialog, answerQuestion, cancel } = await openDialog("question");

    fireEvent.keyDown(dialog, { key: "Escape" });

    await waitFor(() => expect(screen.queryByTestId("question")).toBeNull());
    // The run still waits for the answer, and the screen says so with a way back to it.
    const waiting = screen.getByTestId("question-waiting");
    expect(waiting).toHaveTextContent("Pick one");
    expect(screen.getByTestId("runtime-status").textContent).toMatch(/Running/);
    expect(cancel).not.toHaveBeenCalled();
    expect(answerQuestion).not.toHaveBeenCalled();

    fireEvent.click(within(waiting).getByRole("button", { name: "Answer the question" }));
    const reopened = await screen.findByTestId("question");
    fireEvent.click(within(reopened).getByRole("radio", { name: "A" }));
    fireEvent.click(within(reopened).getByRole("button", { name: "Send" }));

    expect(answerQuestion).toHaveBeenCalledWith("question-1", ["A"]);
    expect(screen.queryByTestId("question-waiting")).toBeNull();
    expect(screen.queryByTestId("question")).toBeNull();
  });

  it("stops the run from the waiting line of a question closed with Escape (#21)", async () => {
    const { dialog, cancel, answerQuestion } = await openDialog("question");
    fireEvent.keyDown(dialog, { key: "Escape" });

    fireEvent.click(within(screen.getByTestId("question-waiting")).getByRole("button", { name: "Stop run" }));

    expect(cancel).toHaveBeenCalledTimes(1);
    expect(answerQuestion).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByTestId("runtime-status").textContent).toMatch(/Cancelled/));
    expect(screen.queryByTestId("question-waiting")).toBeNull();
  });

  it.each(["approval", "question"] as const)(
    "activates on Enter and Space like any button in the %s block",
    async (kind) => {
      const { dialog, cancel } = await openDialog(kind);
      const stop = within(dialog).getByRole("button", { name: /Stop run|停止執行/ });

      // A native button is activated by Enter and Space; jsdom does not do that
      // itself, so do what a browser does for a button that is not prevented.
      stop.focus();
      expect(document.activeElement).toBe(stop);
      expect(stop.tagName).toBe("BUTTON");
      expect(stop).toBeEnabled();
      const enter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
      if (stop.dispatchEvent(enter)) stop.click();

      expect(cancel).toHaveBeenCalledTimes(1);
    },
  );

  it("keeps focus on Deny when the approval opens, with Stop run reachable by Tab", async () => {
    const { dialog } = await openDialog("approval");
    const deny = within(dialog).getByRole("button", { name: "Deny" });
    const stop = within(dialog).getByRole("button", { name: /Stop run|停止執行/ });

    await waitFor(() => expect(document.activeElement).toBe(deny));
    // Tab order inside the block: every control, Stop run last, none removed from it.
    const tabbable = [...dialog.querySelectorAll<HTMLElement>("button, input, [tabindex]")].filter(
      (element) => element.tabIndex >= 0,
    );
    expect(tabbable.map((element) => element.textContent)).toEqual(
      expect.arrayContaining(["Allow", "Deny", "Stop run"]),
    );
    expect(tabbable[tabbable.length - 1]).toBe(stop);
    expect(tabbable.indexOf(stop)).toBeGreaterThan(tabbable.indexOf(deny));
  });

  it("keeps focus on the question's first option, with Stop run reachable by Tab", async () => {
    const { dialog } = await openDialog("question");
    const first = within(dialog).getByRole("radio", { name: "A" });
    const stop = within(dialog).getByRole("button", { name: /Stop run|停止執行/ });

    await waitFor(() => expect(document.activeElement).toBe(first));
    const tabbable = [...dialog.querySelectorAll<HTMLElement>("button, input")].filter(
      (element) => element.tabIndex >= 0,
    );
    expect(tabbable[tabbable.length - 1]).toBe(stop);
    expect(tabbable.indexOf(stop)).toBeGreaterThan(tabbable.indexOf(first));
  });

  it("treats no click beside the block as a decision, and leaves the composer's Stop as it was", async () => {
    const { dialog, cancel, answerApproval } = await openDialog("approval");

    fireEvent.click(dialog.parentElement!);
    fireEvent.click(document.body);

    expect(answerApproval).not.toHaveBeenCalled();
    expect(cancel).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("Remove a bound folder (096 US2, T022)", () => {
  const inUse = { id: "w1", label: "loopplane", availability: "available", actions: [] };
  const other = { id: "w2", label: "other-repo", availability: "available", actions: [] };
  const NOTICE_EN =
    "The folder “loopplane” was removed from LoopPlane. Its files were not changed.";

  afterEach(() => {
    localStorage.clear();
  });

  /** A sidecar whose folder list follows removals and binds, as the real one does. */
  function withFolders(initial = [inUse, other]) {
    let current = [...initial];
    const removeWorkspace = vi.fn(async (id: string) => {
      current = current.filter((folder) => folder.id !== id);
      return { removed: true, workspace_id: id };
    });
    const chooseAndBindWorkspace = vi.fn(async () => {
      const fresh = { id: "w3", label: "fresh", availability: "available", actions: [] };
      current = [...current, fresh];
      return { workspace: fresh };
    });
    const revalidateWorkspace = vi.fn(async () => ({}));
    const run = vi.fn(async function* (_prompt: string, _options: { workspaceId?: string } = {}) {
      yield { type: "assistant-output-increment", payload: { text: "plain reply", turn_index: 0 } } as RawEvent;
      yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
    });
    const transport = stubTransport([], {
      run,
      listWorkspaces: async () => current.map((folder) => ({ ...folder })),
      removeWorkspace,
      chooseAndBindWorkspace,
      revalidateWorkspace,
    } as never);
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
    return { removeWorkspace, chooseAndBindWorkspace, revalidateWorkspace, run };
  }

  async function bound(name = "loopplane") {
    await waitFor(() =>
      expect(screen.getByText(`⌂ ${name}`, { selector: ".session-context-item" })).toBeInTheDocument(),
    );
  }

  function send(text: string) {
    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
    fireEvent.submit(document.querySelector("form.composer")!);
  }

  it("clears the selection, shows the no-folder line and the notice, and picks no other folder", async () => {
    const { removeWorkspace } = withFolders();
    await bound();

    fireEvent.click(screen.getByRole("button", { name: "Remove folder loopplane" }));

    expect(await screen.findByTestId("no-folder-line")).toBeInTheDocument();
    expect(removeWorkspace).toHaveBeenCalledWith("w1");
    expect(screen.getByTestId("folder-removed-notice")).toHaveTextContent(NOTICE_EN);
    expect(
      screen.getByText("No folder bound", { selector: ".session-context-item" }),
    ).toBeInTheDocument();
    // The list was refreshed after the removal and still holds the other ready
    // folder, which is shown but not selected.
    expect(screen.queryByRole("button", { name: "Remove folder loopplane" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove folder other-repo" })).toBeInTheDocument();
    expect(screen.queryByText("⌂ other-repo", { selector: ".session-context-item" })).toBeNull();
  });

  it("sends the next message without a folder: one run request, no retry, no check", async () => {
    const { run, revalidateWorkspace } = withFolders();
    await bound();
    fireEvent.click(screen.getByRole("button", { name: "Remove folder loopplane" }));
    await screen.findByTestId("no-folder-line");

    send("hello");

    await waitFor(() => expect(screen.getByText("plain reply")).toBeInTheDocument());
    expect(run).toHaveBeenCalledTimes(1);
    expect(run.mock.calls[0]![1]!.workspaceId).toBeUndefined();
    expect(revalidateWorkspace).not.toHaveBeenCalled();
    // The refresh at the end of the run did not pick the other folder either.
    expect(screen.getByTestId("no-folder-line")).toBeInTheDocument();
    expect(screen.queryByText("⌂ other-repo", { selector: ".session-context-item" })).toBeNull();
  });

  it("keeps the selection and file tools on when a folder not in use is removed", async () => {
    const { run, removeWorkspace } = withFolders();
    await bound();

    fireEvent.click(screen.getByRole("button", { name: "Remove folder other-repo" }));

    await waitFor(() => expect(removeWorkspace).toHaveBeenCalledWith("w2"));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Remove folder other-repo" })).toBeNull(),
    );
    expect(screen.getByText("⌂ loopplane", { selector: ".session-context-item" })).toBeInTheDocument();
    expect(screen.queryByTestId("no-folder-line")).toBeNull();
    expect(screen.getByTestId("folder-removed-notice")).toHaveTextContent(
      "The folder “other-repo” was removed from LoopPlane. Its files were not changed.",
    );

    send("hello");
    await waitFor(() => expect(run).toHaveBeenCalledTimes(1));
    expect(run.mock.calls[0]![1]!.workspaceId).toBe("w1");
  });

  it("picks a folder automatically again once the person selects one", async () => {
    withFolders();
    await bound();
    fireEvent.click(screen.getByRole("button", { name: "Remove folder loopplane" }));
    await screen.findByTestId("no-folder-line");

    fireEvent.click(screen.getByRole("button", { name: /^other-repo/ }));

    await bound("other-repo");
    expect(screen.queryByTestId("no-folder-line")).toBeNull();
    expect(screen.queryByTestId("folder-removed-notice")).toBeNull();
  });

  it("picks a folder automatically again once the person binds one", async () => {
    const { chooseAndBindWorkspace } = withFolders();
    await bound();
    fireEvent.click(screen.getByRole("button", { name: "Remove folder loopplane" }));
    await screen.findByTestId("no-folder-line");

    fireEvent.click(screen.getAllByRole("button", { name: "Bind a folder…" })[0]!);

    await waitFor(() => expect(chooseAndBindWorkspace).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("no-folder-line")).toBeNull());
  });

  it("shows the notice and the Remove name in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    withFolders();
    await bound();

    fireEvent.click(screen.getByRole("button", { name: "移除資料夾 loopplane" }));

    expect(await screen.findByTestId("folder-removed-notice")).toHaveTextContent(
      "已從 LoopPlane 移除資料夾「loopplane」，裡面的檔案都沒有變動。",
    );
    expect(screen.getByTestId("no-folder-line")).toHaveTextContent(
      "檔案工具已關閉。綁定資料夾後，我才能讀取和修改裡面的檔案。",
    );
  });

  it("leaves everything as it was when the sidecar refuses the removal", async () => {
    const { removeWorkspace } = withFolders();
    removeWorkspace.mockRejectedValueOnce(new Error("desktop.error.busy"));
    await bound();

    fireEvent.click(screen.getByRole("button", { name: "Remove folder loopplane" }));

    await waitFor(() => expect(removeWorkspace).toHaveBeenCalledTimes(1));
    expect(screen.getByText("⌂ loopplane", { selector: ".session-context-item" })).toBeInTheDocument();
    expect(screen.queryByTestId("no-folder-line")).toBeNull();
    expect(screen.queryByTestId("folder-removed-notice")).toBeNull();
  });
});

describe("Folder names in the window (096 US3, T029)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  function showing(label: string, locale: "en" | "zh-TW") {
    localStorage.setItem("loopplane-locale", locale);
    render(
      <DesktopI18nProvider>
        <App
          transport={stubTransport([], {
            listWorkspaces: async () => [{ id: "w1", label, availability: "available", actions: [] }],
          } as never)}
        />
      </DesktopI18nProvider>,
    );
  }

  it.each(["en", "zh-TW"] as const)(
    "names the folder in the header, the context strip and the folder block (%s)",
    async (locale) => {
      showing("notes-demo", locale);

      await waitFor(() =>
        expect(screen.getByText("⌂ notes-demo", { selector: ".session-context-item" })).toBeInTheDocument(),
      );
      expect(document.querySelector(".desktop-topbar .folder-label")?.textContent).toBe("notes-demo");
      expect(screen.getByTestId("workspace-list").textContent).toContain("notes-demo");
    },
  );

  it.each([
    ["en", "Folder"],
    ["zh-TW", "資料夾"],
  ] as const)("shows the stored generic label in the window's language (%s)", async (locale, shown) => {
    showing("Workspace", locale);

    await waitFor(() =>
      expect(screen.getByText(`⌂ ${shown}`, { selector: ".session-context-item" })).toBeInTheDocument(),
    );
    expect(document.querySelector(".desktop-topbar .folder-label")?.textContent).toBe(shown);
    expect(screen.getByTestId("workspace-list").textContent).toContain(shown);
  });

  it("shortens a long name in the header and keeps the whole of it as title and for assistive technology", async () => {
    const long = "a-very-long-folder-name-that-would-not-fit-in-the-sidebar-at-all";
    showing(long, "en");

    await waitFor(() => expect(document.querySelector(".session-context-item [title]")).not.toBeNull());
    const header = document.querySelector(".session-context-item")!;
    expect(header.querySelector("[aria-hidden='true']")!.textContent).toMatch(/…$/);
    expect(header.querySelector("[aria-hidden='true']")!.textContent!.length).toBeLessThan(long.length);
    expect(header.querySelector("[title]")!.getAttribute("title")).toBe(long);
    expect(header.textContent).toContain(long);
  });
});
