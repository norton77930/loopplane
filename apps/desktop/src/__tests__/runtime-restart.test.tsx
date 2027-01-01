/**
 * The window after the local runtime stops (#58): a working restart control,
 * a run cut off mid-stream that ends with an ending, and a composer that does
 * not appear to send while there is no runtime.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { RawEvent } from "@web/api/types";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import { RUNTIME_FAILURE_TEXT } from "../../electron/runtime-wording";
import type { SidecarTransport } from "../sidecar";

type StatusHandler = (event: unknown) => void;

/** The ending of a run whose runtime stopped (#96): no word of the connection or the provider. */
const RUNTIME_LOST = "The local runtime stopped, so the reply is incomplete. Once it is running again, retry.";

function installDesktopApi(app: { status?: () => Promise<{ ready: boolean }>; restartRuntime?: () => Promise<{ ok: boolean }> }) {
  const previous = window.loopplaneDesktop;
  const handle: { emit: StatusHandler } = { emit: () => undefined };
  window.loopplaneDesktop = {
    app: {
      status: app.status ?? (async () => ({ ready: true })),
      shutdown: async () => ({ ok: true }),
      subscribeStatus: (handler: StatusHandler) => {
        handle.emit = handler;
        return () => {
          handle.emit = () => undefined;
        };
      },
      ...(app.restartRuntime ? { restartRuntime: app.restartRuntime } : {}),
    },
  } as never;
  return {
    emit: (params: Record<string, unknown>) =>
      act(() => handle.emit({ method: "runtime.state", params })),
    restore: () => {
      window.loopplaneDesktop = previous;
    },
  };
}

function transportWith(overrides: Record<string, unknown>): SidecarTransport {
  return {
    run: async function* () {},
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
    resetConnection: () => undefined,
    activeSessionId: null,
    activeSubscriptionId: null,
    ...overrides,
  } as unknown as SidecarTransport;
}

function diagnostic(): HTMLElement {
  return screen.getByRole("group", { name: "LoopPlane smoke runtime diagnostic" });
}

/** A run that streams "partial", then waits; `cut()` lets it go on as a dead runtime would. */
function streamingRun() {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const run = async function* () {
    yield { type: "assistant-output-increment", payload: { text: "partial", turn_index: 0 } } as RawEvent;
    await gate;
    // Frames that were already on their way when the runtime died.
    yield { type: "assistant-output-increment", payload: { text: " late words", turn_index: 0 } } as RawEvent;
    throw new Error("connection failed");
  };
  return { run, cut: () => release() };
}

async function sendPrompt(text: string) {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  fireEvent.click(screen.getByText("Send"));
}

describe("restart control for a stopped local runtime (#58)", () => {
  it("shows a restart button, restarts the runtime with it and reconnects", async () => {
    let finish!: (value: { ok: boolean }) => void;
    const restartRuntime = vi.fn(
      () =>
        new Promise<{ ok: boolean }>((resolve) => {
          finish = resolve;
        }),
    );
    const api = installDesktopApi({ restartRuntime });
    const resetConnection = vi.fn();
    try {
      render(<App transport={transportWith({ resetConnection })} />);
      api.emit({ state: "failed", recovery: "restart_runtime" });

      const button = await within(diagnostic()).findByRole("button", { name: "Restart runtime" });
      expect(diagnostic()).not.toHaveTextContent("Restart LoopPlane");
      fireEvent.click(button);
      expect(restartRuntime).toHaveBeenCalledTimes(1);
      expect(within(diagnostic()).getByRole("button", { name: "Restarting…" })).toBeDisabled();

      api.emit({ state: "ready" });
      await act(async () => finish({ ok: true }));

      await waitFor(() => expect(screen.getByTestId("runtime-status")).toHaveTextContent(/ready/i));
      expect(within(diagnostic()).queryByRole("button")).toBeNull();
      // The old runtime's conversation handle died with it; the next message opens a new one.
      expect(resetConnection).toHaveBeenCalledTimes(1);
      expect(screen.getByText("Send")).toBeEnabled();
    } finally {
      api.restore();
    }
  });

  it("offers the button again with the cause when the restart fails", async () => {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: false }) });
    try {
      render(<App transport={transportWith({})} />);
      api.emit({ state: "failed", recovery: "restart_runtime" });
      fireEvent.click(await within(diagnostic()).findByRole("button", { name: "Restart runtime" }));
      api.emit({
        state: "failed",
        recovery: "restart_runtime",
        diagnostic: "The local runtime is unavailable: it did not start in time.",
      });

      await waitFor(() =>
        expect(diagnostic()).toHaveTextContent("it did not start in time"),
      );
      expect(await within(diagnostic()).findByRole("button", { name: "Restart runtime" })).toBeEnabled();
    } finally {
      api.restore();
    }
  });

  it("offers no restart when the installation has to be repaired", async () => {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    try {
      render(<App transport={transportWith({})} />);
      api.emit({
        state: "failed",
        recovery: "reinstall_application",
        diagnostic: "The bundled sidecar could not be started. Reinstall LoopPlane.",
      });
      await waitFor(() => expect(diagnostic()).toHaveTextContent("Reinstall LoopPlane"));
      expect(within(diagnostic()).queryByRole("button")).toBeNull();
    } finally {
      api.restore();
    }
  });
});

describe("a run cut off by the local runtime stopping (#58)", () => {
  it("ends the run with an ending, adds nothing after it and keeps the composer from sending", async () => {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    const { run, cut } = streamingRun();
    try {
      render(<App transport={transportWith({ run })} />);
      await sendPrompt("go");
      await screen.findByText("partial");

      api.emit({ state: "failed", recovery: "restart_runtime" });
      cut();

      const ending = await screen.findByTestId("run-ending");
      expect(ending).toHaveAttribute("data-state", "failed");
      expect(ending).toHaveTextContent(RUNTIME_LOST);
      await waitFor(() =>
        expect(screen.getByTestId("runtime-status")).toHaveTextContent("Runtime unavailable"),
      );
      expect(screen.queryByText(/late words/)).toBeNull();
      expect(screen.getByLabelText("LoopPlane smoke prompt")).toBeDisabled();
      expect(screen.getByText("Send")).toBeDisabled();
      expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    } finally {
      api.restore();
    }
  });

  it("does the same when the failed request is heard before the runtime's stop", async () => {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    const { run, cut } = streamingRun();
    let ready = true;
    try {
      render(
        <App
          transport={transportWith({ run, status: async () => ({ ready }) })}
        />,
      );
      await sendPrompt("go");
      await screen.findByText("partial");

      // The submit fails first; main already knows the runtime is gone.
      ready = false;
      cut();

      const ending = await screen.findByTestId("run-ending");
      expect(ending).toHaveAttribute("data-state", "failed");
      expect(ending).toHaveTextContent(RUNTIME_LOST);
      await waitFor(() =>
        expect(screen.getByTestId("runtime-status")).toHaveTextContent("Runtime unavailable"),
      );
      expect(screen.getByText("Send")).toBeDisabled();

      api.emit({ state: "failed", recovery: "restart_runtime" });
      expect(await within(diagnostic()).findByRole("button", { name: "Restart runtime" })).toBeEnabled();
      expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
    } finally {
      api.restore();
    }
  });
});

/**
 * A transport shaped like `SidecarTransport` across a restart: the first run opens
 * the conversation; `resetConnection` forgets the dead runtime's handle; the next
 * send reopens the conversation with `resume`, and the new runtime's subscription
 * carries only the new run's frames (the sidecar replays nothing on resume).
 */
function restartableTransport(runs: Array<() => AsyncGenerator<RawEvent>>) {
  let sessionId: string | null = null;
  let next = 0;
  const resume = vi.fn(async (id: string) => {
    sessionId = id;
  });
  const transport = transportWith({
    resume,
    resetConnection: () => {
      sessionId = null;
    },
    run: () => {
      sessionId ??= "session-1";
      const run = runs[next++];
      if (!run) throw new Error("no run left");
      return run();
    },
  });
  Object.defineProperty(transport, "activeSessionId", { get: () => sessionId });
  Object.defineProperty(transport, "activeSubscriptionId", { get: () => sessionId && "subscription" });
  return { transport, resume };
}

function messages(): Array<[string, string]> {
  return Array.from(document.querySelectorAll("article[data-kind]")).map((article) => [
    article.getAttribute("data-kind") ?? "",
    article.querySelector(".bubble, .markdown")?.textContent ?? article.textContent ?? "",
  ]);
}

describe("the first message after a restart (#58)", () => {
  it("gets its own reply, leaves the lost run's reply alone and settles", async () => {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    const lost = streamingRun();
    const { transport, resume } = restartableTransport([
      lost.run,
      async function* () {
        yield { type: "assistant-output-increment", payload: { text: "Hello there, nice to meet.", turn_index: 0 } } as RawEvent;
        yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
      },
    ]);
    try {
      render(<App transport={transport} />);
      await sendPrompt("Write a long essay.");
      await screen.findByText("partial");

      api.emit({ state: "failed", recovery: "restart_runtime" });
      lost.cut();
      const failed = await screen.findByTestId("run-ending");
      expect(failed).toHaveAttribute("data-state", "failed");
      // No retry while there is no runtime to send it to.
      expect(within(failed).queryByRole("button", { name: "Retry" })).toBeNull();

      api.emit({ state: "ready" });
      await waitFor(() => expect(screen.getByText("Send")).toBeEnabled());
      expect(within(screen.getByTestId("run-ending")).getByRole("button", { name: "Retry" })).toBeEnabled();

      await sendPrompt("Say hello in five words.");
      await waitFor(() => expect(document.body).toHaveTextContent("Hello there, nice to meet."));
      expect(resume).toHaveBeenCalledWith("session-1", undefined);

      const shown = messages();
      expect(shown.map(([kind]) => kind)).toEqual(["user", "assistant", "user", "assistant"]);
      expect(shown[1]?.[1]).toContain("partial");
      expect(shown[1]?.[1]).not.toContain("Hello");
      expect(shown[3]?.[1]).toContain("Hello there, nice to meet.");
      await waitFor(() => expect(screen.getByTestId("run-ending")).toHaveAttribute("data-state", "completed"));
      expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
      expect(screen.queryByText("Replying…")).toBeNull();
    } finally {
      api.restore();
    }
  });

  it("is the lost one again when Retry is pressed on its ending (#96)", async () => {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    const lost = streamingRun();
    const { transport, resume } = restartableTransport([
      lost.run,
      async function* () {
        yield { type: "assistant-output-increment", payload: { text: "The whole essay.", turn_index: 0 } } as RawEvent;
        yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
      },
    ]);
    const run = vi.spyOn(transport, "run");
    try {
      render(<App transport={transport} />);
      await sendPrompt("Write a long essay.");
      await screen.findByText("partial");
      api.emit({ state: "failed", recovery: "restart_runtime" });
      lost.cut();
      api.emit({ state: "ready" });

      fireEvent.click(await within(screen.getByTestId("run-ending")).findByRole("button", { name: "Retry" }));

      await waitFor(() => expect(document.body).toHaveTextContent("The whole essay."));
      expect(run.mock.calls.map(([prompt]) => prompt)).toEqual(["Write a long essay.", "Write a long essay."]);
      expect(resume).toHaveBeenCalledWith("session-1", undefined);
      await waitFor(() => expect(screen.getByTestId("run-ending")).toHaveAttribute("data-state", "completed"));
    } finally {
      api.restore();
    }
  });
});

describe("what the lost run still brings once the runtime is ready again (#96)", () => {
  async function loseRunThenReady(...next: Array<() => AsyncGenerator<RawEvent>>) {
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    const lost = streamingRun();
    render(<App transport={restartableTransport([lost.run, ...next]).transport} />);
    await sendPrompt("Write a long essay.");
    await screen.findByText("partial");
    api.emit({ state: "failed", recovery: "restart_runtime" });
    api.emit({ state: "ready" });
    await waitFor(() => expect(screen.getByText("Send")).toBeEnabled());
    return { ...api, cut: () => act(async () => lost.cut()) };
  }

  it("is not shown, and leaves the window ready", async () => {
    const page = await loseRunThenReady();
    try {
      await page.cut();

      expect(document.body).not.toHaveTextContent("late words");
      expect(screen.getByTestId("runtime-status")).toHaveTextContent(/ready/i);
      expect(screen.getByTestId("run-ending")).toHaveTextContent(RUNTIME_LOST);
    } finally {
      page.restore();
    }
  });

  it("does not touch the run that goes on meanwhile", async () => {
    let finish!: () => void;
    const answered = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const page = await loseRunThenReady(async function* () {
      yield { type: "assistant-output-increment", payload: { text: "Hello", turn_index: 0 } } as RawEvent;
      await answered;
      yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
    });
    try {
      await sendPrompt("Say hello.");
      await screen.findByText("Hello");
      await page.cut();

      expect(document.body).not.toHaveTextContent("late words");
      expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled();
      await act(async () => finish());
      await waitFor(() => expect(screen.getByTestId("run-ending")).toHaveAttribute("data-state", "completed"));
    } finally {
      page.restore();
    }
  });
});

/** The page a reload brings: main's word can come before, after or without the status reply. */
function reloadedPage() {
  let answer!: (status: Record<string, unknown>) => Promise<void>;
  let refuse!: () => Promise<void>;
  const reply = new Promise<Record<string, unknown>>((resolve, reject) => {
    answer = (status) => act(async () => resolve(status));
    refuse = () => act(async () => reject(new Error("no handler")));
  });
  const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
  render(<App transport={transportWith({ status: () => reply })} initialPhase="starting" />);
  return { ...api, answer, refuse };
}

describe("a window reloaded after the local runtime stopped (#96)", () => {
  const FAILURE = { state: "failed", recovery: "restart_runtime" };
  const status = () => screen.getByTestId("runtime-status");
  const restart = () => within(diagnostic()).queryByRole("button", { name: "Restart runtime" });

  it("offers the restart when only main's event tells of it", async () => {
    const page = reloadedPage();
    try {
      // Main had not bound the handlers again when the page asked.
      await page.refuse();
      page.emit(FAILURE);

      expect(status()).toHaveTextContent("Runtime unavailable");
      expect(diagnostic()).toHaveTextContent("The local runtime stopped.");
      expect(restart()).toBeEnabled();
    } finally {
      page.restore();
    }
  });

  it("offers the restart when only the status reply tells of it", async () => {
    const page = reloadedPage();
    try {
      expect(status()).toHaveTextContent(/starting/i);
      await page.answer({ ready: false, failure: FAILURE });

      expect(status()).toHaveTextContent("Runtime unavailable");
      expect(diagnostic()).toHaveTextContent("The local runtime stopped.");
      expect(restart()).toBeEnabled();
    } finally {
      page.restore();
    }
  });

  it.each([
    ["with nothing more", { ready: false }],
    ["with the failure", { ready: false, failure: FAILURE }],
  ])("stays unavailable when a status reply comes after the event, %s", async (_what, late) => {
    const page = reloadedPage();
    try {
      page.emit(FAILURE);
      await page.answer(late);

      expect(status()).toHaveTextContent("Runtime unavailable");
      expect(restart()).toBeEnabled();
    } finally {
      page.restore();
    }
  });

  it("stays ready when an older reply still tells of the failure", async () => {
    const page = reloadedPage();
    try {
      page.emit({ state: "ready" });
      await page.answer({ ready: false, failure: FAILURE });

      expect(status()).toHaveTextContent(/ready/i);
      expect(restart()).toBeNull();
    } finally {
      page.restore();
    }
  });

  it("stays ready when an older request is refused", async () => {
    const page = reloadedPage();
    try {
      page.emit({ state: "ready" });
      await page.refuse();

      expect(status()).toHaveTextContent(/ready/i);
    } finally {
      page.restore();
    }
  });

  it.each([
    ["ready", { state: "ready" }, /ready/i, false],
    ["the failure", FAILURE, "Runtime unavailable", true],
  ])("says starting while a restart is under way, then %s", async (_what, outcome, text, offered) => {
    const page = reloadedPage();
    try {
      await page.refuse();
      page.emit({ state: "starting" });
      expect(status()).toHaveTextContent(/starting/i);
      expect(diagnostic()).not.toHaveTextContent(/unavailable/i);
      expect(screen.getByTestId("session-list")).toHaveTextContent("Loading conversations…");

      page.emit(outcome);
      expect(status()).toHaveTextContent(text);
      expect(restart() !== null).toBe(offered);
    } finally {
      page.restore();
    }
  });
});

describe("why the local runtime did not come up, in the chosen language (#96)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  function mount(locale: string) {
    localStorage.setItem("loopplane-locale", locale);
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    render(
      <DesktopI18nProvider>
        <App transport={transportWith({})} />
      </DesktopI18nProvider>,
    );
    return api;
  }

  it.each(Object.entries(RUNTIME_FAILURE_TEXT))("words the reason %s", async (reason, text) => {
    const api = mount("zh-TW");
    try {
      api.emit({ state: "failed", reason, diagnostic: text.en, recovery: "restart_runtime" });
      expect(diagnostic()).toHaveTextContent(text["zh-TW"]);
      expect(diagnostic()).not.toHaveTextContent(text.en);

      fireEvent.change(screen.getByRole("combobox", { name: "語言" }), { target: { value: "en" } });
      expect(diagnostic()).toHaveTextContent(text.en);
    } finally {
      api.restore();
    }
  });

  it.each(["quantum-flux", "toString", 7])("shows main's own text for the unknown reason %j", async (reason) => {
    const api = mount("zh-TW");
    try {
      api.emit({ state: "failed", reason, diagnostic: "Something new went wrong.", recovery: "restart_runtime" });
      expect(diagnostic()).toHaveTextContent("Something new went wrong.");
    } finally {
      api.restore();
    }
  });

  it.each([
    ["is told by its reason", { reason: "incompatible", diagnostic: "Wrong version." }, true],
    ["is told by its text when main gives no reason", { diagnostic: "The local runtime is incompatible." }, true],
    ["is not told by a text when the reason says otherwise", { reason: "exited", diagnostic: "Not incompatible, but gone." }, false],
  ])("an incompatible runtime %s", async (_what, params, incompatible) => {
    const api = mount("en");
    try {
      api.emit({ state: "failed", recovery: "restart_runtime", ...params });
      const button = within(diagnostic()).queryByRole("button", { name: "Restart runtime" });
      // An incompatible runtime would only come back incompatible.
      expect(button === null).toBe(incompatible);
    } finally {
      api.restore();
    }
  });
});

describe("the stopped-runtime banner in the chosen language (#58)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  it("follows a language chosen after the window opened", async () => {
    localStorage.setItem("loopplane-locale", "en");
    const api = installDesktopApi({ restartRuntime: async () => ({ ok: true }) });
    try {
      render(
        <DesktopI18nProvider>
          <App transport={transportWith({})} />
        </DesktopI18nProvider>,
      );
      await waitFor(() => expect(screen.getByTestId("runtime-status")).toHaveTextContent(/ready/i));
      fireEvent.change(screen.getByRole("combobox", { name: "Language" }), { target: { value: "zh-TW" } });
      api.emit({ state: "failed", recovery: "restart_runtime" });

      await waitFor(() => expect(diagnostic()).toHaveTextContent("本機執行環境已停止。"));
      expect(diagnostic()).not.toHaveTextContent("The local runtime stopped.");

      fireEvent.change(screen.getByRole("combobox", { name: "語言" }), { target: { value: "en" } });
      await waitFor(() => expect(diagnostic()).toHaveTextContent("The local runtime stopped."));
    } finally {
      api.restore();
    }
  });
});
