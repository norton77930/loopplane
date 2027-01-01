// The "no model provider" banner says so only when there truly is none (#56).
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import type { SidecarTransport } from "../sidecar";
import { DesktopI18nProvider } from "../i18n";
import type { ProviderView } from "../global";

function transport(): SidecarTransport {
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
    activeSessionId: null,
    activeSubscriptionId: null,
  } as unknown as SidecarTransport;
}

const previousApi = window.loopplaneDesktop;

function renderWithProvider(view: ProviderView | null) {
  const get = vi.fn().mockResolvedValue(view);
  window.loopplaneDesktop = { providers: { get } } as unknown as typeof window.loopplaneDesktop;
  render(
    <DesktopI18nProvider>
      <App transport={transport()} />
    </DesktopI18nProvider>,
  );
  return get;
}

afterEach(() => {
  window.loopplaneDesktop = previousApi;
  localStorage.clear();
});

describe("provider banner", () => {
  it("shows when no provider is available from any source", async () => {
    const get = renderWithProvider(null);

    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(await screen.findByText(/no model provider is set up/i)).toBeInTheDocument();
  });

  it("is absent when the provider comes from the environment", async () => {
    const get = renderWithProvider({
      provider: "",
      modelId: "",
      hasKey: false,
      keyHint: null,
      source: "environment",
    });

    await waitFor(() => expect(get).toHaveBeenCalled());
    // Let the loaded flag settle before asserting an absence.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByText(/no model provider is set up/i)).not.toBeInTheDocument();
  });

  it("stays away after Remove while the running runtime still has the provider (#96)", async () => {
    let stored: ProviderView | null = {
      provider: "anthropic",
      modelId: "secret-model",
      hasKey: true,
      keyHint: null,
    };
    let startedWithProvider = true;
    let emit: (event: unknown) => void = () => undefined;
    const clear = vi.fn(async () => {
      stored = null;
      return { ok: true };
    });
    window.loopplaneDesktop = {
      app: {
        subscribeStatus: (handler: (event: unknown) => void) => {
          emit = handler;
          return () => undefined;
        },
      },
      providers: { get: async () => stored, catalog: async () => [], clear },
    } as unknown as typeof window.loopplaneDesktop;
    const app = () => (
      <DesktopI18nProvider>
        <App
          transport={
            { ...transport(), status: async () => ({ ready: true, startedWithProvider }) } as unknown as SidecarTransport
          }
        />
      </DesktopI18nProvider>
    );
    const banner = () => screen.queryByText(/no model provider is set up, so replies/i);
    const settle = () => act(async () => new Promise((resolve) => setTimeout(resolve, 20)));

    const page = render(app());
    fireEvent.click(await screen.findByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("tab", { name: "Model provider" }));
    fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
    await waitFor(() => expect(clear).toHaveBeenCalled());
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(screen.getByLabelText("LoopPlane smoke prompt")).toBeInTheDocument();
    expect(banner()).toBeNull();

    // The reloaded window asks again and is told the same.
    page.unmount();
    render(app());
    await settle();
    expect(banner()).toBeNull();

    // The next runtime starts without a provider.
    startedWithProvider = false;
    act(() => emit({ method: "runtime.state", params: { state: "failed", recovery: "restart_runtime" } }));
    act(() => emit({ method: "runtime.state", params: { state: "ready" } }));
    await waitFor(() => expect(banner()).toBeInTheDocument());
  });

  describe("while main's status does not answer (#96)", () => {
    type Status = { ready: boolean; startedWithProvider: boolean };
    const banner = () => screen.queryByText(/no model provider is set up, so replies/i);

    /** No provider is stored; each status request gets what `next` says at that moment. */
    async function open(get: () => Promise<ProviderView | null>, first: Status | "fails") {
      let emit: (event: unknown) => void = () => undefined;
      let next = first;
      const status = async () => {
        if (next === "fails") throw new Error("no handler");
        return next;
      };
      window.loopplaneDesktop = {
        app: {
          subscribeStatus: (handler: (event: unknown) => void) => {
            emit = handler;
            return () => undefined;
          },
        },
        providers: { get },
      } as unknown as typeof window.loopplaneDesktop;
      const settle = () => act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
      render(
        <DesktopI18nProvider>
          <App transport={{ ...transport(), status } as unknown as SidecarTransport} />
        </DesktopI18nProvider>,
      );
      await settle();
      return async (status: Status | "fails") => {
        next = status;
        act(() => emit({ method: "runtime.state", params: { state: "ready" } }));
        await settle();
      };
    }

    it.each([true, false])("waits for the first answer, startedWithProvider: %s", async (startedWithProvider) => {
      const ready = await open(async () => null, "fails");
      await ready("fails");
      expect(banner()).toBeNull();

      await ready({ ready: true, startedWithProvider });
      expect(banner() !== null).toBe(!startedWithProvider);
    });

    it.each([true, false])("keeps the last answer, startedWithProvider: %s", async (startedWithProvider) => {
      const ready = await open(async () => null, { ready: true, startedWithProvider });
      await ready("fails");
      expect(banner() !== null).toBe(!startedWithProvider);
    });

    it("still shows when the stored setting cannot be read", async () => {
      const unreadable = async () => Promise.reject(new Error("unreadable"));
      await open(unreadable, { ready: true, startedWithProvider: false });
      expect(banner()).toBeInTheDocument();
    });
  });
});
