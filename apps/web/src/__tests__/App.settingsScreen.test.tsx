import { fireEvent, render, screen, within } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import { App } from "../App";

function makeClient(): ApiClient {
  return {
    listSessions: async () => [],
    listModels: async () => [],
    history: async () => [],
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
    expect(names).toEqual(["Agent controls", "Memory", "Skills", "MCP", "Workspace", "Schedules", "Model default"]);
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
