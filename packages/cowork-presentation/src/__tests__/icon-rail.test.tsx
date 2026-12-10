import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AppShell } from "../components/AppShell";
import { IconRail } from "../components/IconRail";
import { pressTab } from "./tab-order";

function rail(props: Partial<Parameters<typeof IconRail>[0]> = {}) {
  return (
    <IconRail
      onNewConversation={() => undefined}
      onToggleConversations={() => undefined}
      conversationsOpen
      onOpenSettings={() => undefined}
      {...props}
    />
  );
}

describe("IconRail", () => {
  it("reaches new conversation, the list, log out and settings in that order", () => {
    render(
      <>
        {rail({ onLogout: () => undefined })}
        <aside>
          <button type="button">First conversation</button>
        </aside>
      </>,
    );

    const names = within(screen.getByRole("navigation", { name: "Main navigation" }))
      .getAllByRole("button")
      .map((button) => button.getAttribute("aria-label"));
    expect(names).toEqual(["New conversation", "Conversations", "Log out", "Settings"]);

    screen.getByRole("button", { name: "New conversation" }).focus();
    pressTab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Conversations" }));
    pressTab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Log out" }));
    pressTab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Settings" }));
    pressTab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "First conversation" }));
  });

  it("draws no log out where the host has no session to end", () => {
    render(rail());
    expect(screen.queryByRole("button", { name: "Log out" })).toBeNull();
  });

  it("says in attributes what is current, open and pressed", () => {
    const { rerender } = render(rail({ conversationsOpen: false, newConversationCurrent: true, settingsOpen: true }));
    expect(screen.getByRole("button", { name: "New conversation" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("button", { name: "Conversations" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "Settings" })).toHaveAttribute("aria-pressed", "true");

    rerender(rail({ conversationsOpen: true }));
    expect(screen.getByRole("button", { name: "Conversations" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "New conversation" })).not.toHaveAttribute("aria-current");
  });

  it("fires each button and points the list button at the panel", () => {
    const onNewConversation = vi.fn();
    const onToggleConversations = vi.fn();
    const onOpenSettings = vi.fn();
    const onLogout = vi.fn();
    render(rail({ onNewConversation, onToggleConversations, onOpenSettings, onLogout }));

    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    fireEvent.click(screen.getByRole("button", { name: "Conversations" }));
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect([onNewConversation, onToggleConversations, onOpenSettings, onLogout].map((fn) => fn.mock.calls.length)).toEqual([
      1, 1, 1, 1,
    ]);
    expect(screen.getByRole("button", { name: "Conversations" })).toHaveAttribute("aria-controls", "conversation-panel");
  });

  it("controls the panel the shell draws", () => {
    render(
      <AppShell rail={rail()} sidebar={<div>List</div>} header={<header>H</header>} composer={<div>C</div>}>
        <main>M</main>
      </AppShell>,
    );

    const controls = screen.getByRole("button", { name: "Conversations" }).getAttribute("aria-controls");
    expect(document.getElementById(controls!)).toBe(screen.getByRole("complementary", { name: "Conversations" }));
  });
});
