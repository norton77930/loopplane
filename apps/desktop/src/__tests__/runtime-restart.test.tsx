/**
 * The window after the local runtime stops (#58): a working restart control,
 * a run cut off mid-stream that ends with an ending, and a composer that does
 * not appear to send while there is no runtime.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { RawEvent } from "@web/api/types";

import { App } from "../App";
import type { SidecarTransport } from "../sidecar";

type StatusHandler = (event: unknown) => void;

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
      expect(ending).toHaveTextContent(/error/i);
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
      expect(ending).toHaveTextContent(/error/i);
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
