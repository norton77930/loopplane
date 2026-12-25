import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { RawEvent } from "../api/types";
import { App } from "../App";

function makeClient(overrides: Record<string, unknown> = {}): ApiClient {
  return {
    listSessions: async () => [],
    listModels: async () => [],
    messages: async () => ({ open: true, running: false, stored: true, items: [] }),
    inspectSkills: async () => ({ skills: [], problems: [] }),
    inspectTools: async () => [],
    inspectMcp: async () => [],
    inspectMemory: async () => [],
    listMemoryEntries: async () => [],
    listManagedSkills: async () => [],
    listMcpConfigurations: async () => [],
    listWorkspaceContexts: async () => [],
    listSchedules: async () => [],
    getModelDefault: async () => ({ model_id: null, label: null, status: "fallback", updated_at: null }),
    getCapabilitySettings: async () => ({
      storage_available: true,
      mutations_enabled: true,
      runtime_activation_enabled: true,
      mcp_endpoint_policy_available: true,
      schedule_runner_available: true,
    }),
    ...overrides,
  } as unknown as ApiClient;
}

describe("settings screen in the new layout", () => {
  it("takes the whole width beside the rail: no conversation panel and no activity column", async () => {
    render(<App client={makeClient()} />);
    expect(screen.getByRole("complementary", { name: "Activity" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("tablist", { name: "Settings categories" });

    expect(screen.queryByRole("complementary", { name: "Activity" })).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Conversations" })).toBeNull();
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
  });

  it("lists only the sections that apply to the web, with the open one marked", async () => {
    render(<App client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));

    const list = await screen.findByRole("tablist", { name: "Settings categories" });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Settings");
    const names = within(list).getAllByRole("tab").map((tab) => tab.textContent);
    expect(names).toEqual(["Agent controls", "Memory", "Skills", "MCP", "Folder", "Schedules", "Model default"]);
    expect(within(list).getByRole("tab", { name: "Memory" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("tab", { name: "Model provider" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "Capabilities" })).toBeNull();
    expect(screen.queryByRole("button", { name: /backup/i })).toBeNull();
  });

  it("returns to the conversation panel from the rail's list button", async () => {
    render(<App client={makeClient()} />);
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("tablist", { name: "Settings categories" });

    fireEvent.click(screen.getByRole("button", { name: "Conversations" }));

    expect(screen.queryByRole("tablist", { name: "Settings categories" })).toBeNull();
    expect(screen.getByRole("complementary", { name: "Conversations" })).toBeInTheDocument();
  });
});

describe("a waiting approval while the settings screen is open (#76)", () => {
  // The activity column is not drawn on the settings screen, so the approval is shown above it:
  // leaving the screen would lose what the person was editing, and a hidden approval would
  // stall the run with nothing on screen to say so.
  const waitingClient = (answerApproval: ReturnType<typeof vi.fn>) =>
    makeClient({
      openSession: async () => ({ session_id: "s1" }),
      submit: async () => ({}),
      answerApproval,
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        yield { type: "approval-requested", payload: { request_id: "r1", tool_name: "danger", input_summary: "x" } };
      },
    });

  it("shows it above the settings screen and answers it from there", async () => {
    const answerApproval = vi.fn().mockResolvedValue(undefined);
    render(<App client={waitingClient(answerApproval)} />);
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByTestId("approval");

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("tablist", { name: "Settings categories" });

    expect(screen.queryByRole("complementary", { name: "Activity" })).toBeNull();
    const block = screen.getByTestId("approval");
    fireEvent.click(within(block).getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(answerApproval).toHaveBeenCalledWith("s1", "r1", { allow: false }));
    expect(screen.queryByTestId("approval")).toBeNull();
    expect(screen.getByRole("tablist", { name: "Settings categories" })).toBeInTheDocument();
  });

  it("returns to the activity column when the person goes back to the conversation", async () => {
    render(<App client={waitingClient(vi.fn())} />);
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByTestId("approval");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await screen.findByRole("tablist", { name: "Settings categories" });

    fireEvent.click(screen.getByRole("button", { name: "Conversations" }));

    expect(screen.getByRole("complementary", { name: "Activity" })).toContainElement(screen.getByTestId("approval"));
  });
});
