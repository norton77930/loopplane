// The "no model provider" banner says so only when there truly is none (#56).
import { render, screen, waitFor } from "@testing-library/react";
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
});
