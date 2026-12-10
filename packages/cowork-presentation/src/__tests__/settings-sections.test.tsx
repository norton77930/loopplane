import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AppShell } from "../components/AppShell";
import { CapabilitySettingsView } from "../components/CapabilitySettingsView";

const TABS = [
  { id: "provider", label: "Model provider" },
  { id: "memory", label: "Memory" },
  { id: "skills", label: "Skills" },
  { id: "mcp", label: "MCP" },
];

function view(props: Partial<Parameters<typeof CapabilitySettingsView>[0]> = {}) {
  return (
    <CapabilitySettingsView
      title="Settings"
      categoriesLabel="Settings categories"
      backLabel="Back to chat"
      tabs={TABS}
      renderTab={(id) => <p>content of {id}</p>}
      {...props}
    />
  );
}

describe("settings section list", () => {
  it("lists the sections it is given, marks the open one and shows only its content", () => {
    render(view({ initialTabId: "skills" }));

    const list = screen.getByRole("tablist", { name: "Settings categories" });
    expect(within(list).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(TABS.map((tab) => tab.label));
    expect(within(list).getByRole("tab", { selected: true })).toHaveTextContent("Skills");
    expect(screen.getByRole("tabpanel", { name: "Skills" })).toHaveTextContent("content of skills");
    expect(screen.queryByText("content of memory")).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Settings");
  });

  it("opens the first section when none is named", () => {
    render(view());
    expect(screen.getByRole("tab", { selected: true })).toHaveTextContent("Model provider");
  });

  it("moves between sections with the arrow, Home and End keys and wraps around", () => {
    render(view());
    const [provider, memory, , mcp] = screen.getAllByRole("tab");

    provider!.focus();
    fireEvent.keyDown(provider!, { key: "ArrowDown" });
    expect(memory).toHaveAttribute("aria-selected", "true");
    expect(document.activeElement).toBe(memory);

    fireEvent.keyDown(memory!, { key: "End" });
    expect(document.activeElement).toBe(mcp);
    fireEvent.keyDown(mcp!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(provider);
    fireEvent.keyDown(provider!, { key: "ArrowUp" });
    expect(document.activeElement).toBe(mcp);
    fireEvent.keyDown(mcp!, { key: "Home" });
    expect(document.activeElement).toBe(provider);
    expect(provider).toHaveAttribute("aria-selected", "true");
  });

  it("keeps one section in the tab order, the open one", () => {
    render(view({ initialTabId: "memory" }));
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.getAttribute("tabindex"))).toEqual(["-1", "0", "-1", "-1"]);
  });

  it("offers a way back only when the host gave one", () => {
    const onBack = vi.fn();
    const { rerender } = render(view());
    expect(screen.queryByRole("button", { name: "Back to chat" })).toBeNull();

    rerender(view({ onBack }));
    fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it("shows the host status beside the title", () => {
    render(view({ status: <span role="status">Editing is turned off</span> }));
    expect(screen.getByRole("status")).toHaveTextContent("Editing is turned off");
  });
});

describe("capability availability list", () => {
  const capabilities = [{ id: "mcp", label: "MCP", available: true, status: "available", actions: [] }] as never;

  it("shows above every section when no section is named for it", () => {
    render(view({ capabilities, initialTabId: "memory" }));
    expect(screen.getByLabelText("Capability status")).toHaveTextContent("MCP");
  });

  it("shows only on the section it is named for", () => {
    render(view({ capabilities, capabilitiesTabId: "mcp", initialTabId: "memory" }));
    expect(screen.queryByLabelText("Capability status")).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: "MCP" }));
    expect(screen.getByLabelText("Capability status")).toHaveTextContent("MCP");
  });
});

describe("a screen that is not a conversation", () => {
  const shell = (bare: boolean) => (
    <AppShell
      rail={<nav aria-label="Rail" />}
      sidebar={<p>list</p>}
      sidebarOpen
      header={<h1>Conversation title</h1>}
      banner={<p role="alert">Something failed</p>}
      composer={<textarea aria-label="Prompt" />}
      panel={<p>activity content</p>}
      bare={bare}
    >
      <p>body</p>
    </AppShell>
  );

  it("keeps the rail and the body but drops the panel, the header, the banner and the activity column", () => {
    const { rerender } = render(shell(false));
    expect(screen.getByRole("complementary", { name: "Activity" })).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Conversations" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Conversation title" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();

    rerender(shell(true));
    expect(screen.queryByRole("complementary", { name: "Activity" })).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Conversations" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Conversation title" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("navigation", { name: "Rail" })).toBeInTheDocument();
    expect(screen.getByText("body")).toBeInTheDocument();
  });
});
