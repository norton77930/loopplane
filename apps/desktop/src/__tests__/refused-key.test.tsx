// After the provider refused the key, the ending leads to the settings that hold it; a waiting
// approval says how long it has waited (#81).
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { SidecarTransport } from "../sidecar";
import type { RawEvent } from "@web/api/types";

const settle = (ms = 50) =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });

async function send(run: () => AsyncGenerator<RawEvent>) {
  window.loopplaneDesktop = {
    providers: { get: vi.fn().mockResolvedValue({ provider: "anthropic", modelId: "m", hasKey: true, keyHint: null }), catalog: async () => [] },
  } as unknown as typeof window.loopplaneDesktop;
  const transport = {
    run,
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
  render(
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>,
  );
  await settle();
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
  fireEvent.click(document.querySelector("button[type=submit]")!);
  await settle();
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  delete (window as unknown as { loopplaneDesktop?: unknown }).loopplaneDesktop;
});

describe("a run the provider refused", () => {
  it("opens the provider settings from its ending", async () => {
    await send(async function* () {
      yield { type: "run-terminated", payload: { reason: "unrecoverable-error", turns_taken: 0, cause: "auth-rejected" } };
    });

    fireEvent.click(within(screen.getByTestId("run-ending")).getByRole("button", { name: "Open provider settings" }));
    await settle();

    expect(screen.getByRole("tab", { name: /provider/i })).toHaveAttribute("aria-selected", "true");
  });
});

describe("an approval that waits", () => {
  it("says how long", async () => {
    let done = () => {};
    const gate = new Promise<void>((resolve) => (done = resolve));
    await send(async function* () {
      yield { type: "approval-requested", payload: { request_id: "r1", tool_name: "write_file", input_summary: "a.md" } };
      await gate;
    });
    expect(screen.getByTestId("approval")).not.toHaveTextContent("waiting");

    await settle(1_200);

    expect(screen.getByTestId("approval")).toHaveTextContent(/waiting 0:0[1-3]/);
    done();
  });
});
