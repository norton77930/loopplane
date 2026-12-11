import { fireEvent, render, screen } from "@testing-library/react";

import { AppShell } from "../components/AppShell";

const slots = {
  rail: <nav aria-label="Rail">Rail</nav>,
  sidebar: <div>Conversations list</div>,
  header: <header>Header</header>,
  composer: <div>Composer</div>,
};

describe("AppShell frame state", () => {
  it("docks the conversation panel beside the conversation", () => {
    const { container } = render(
      <AppShell {...slots}>
        <main>Messages</main>
      </AppShell>,
    );

    const shell = container.querySelector(".shell");
    expect(shell).toHaveAttribute("data-panel-open", "true");
    expect(shell).toHaveAttribute("data-panel-overlay", "false");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("complementary", { name: "Conversations" })).toBeVisible();
  });

  it("opens the panel as a modal overlay that dismisses by button and by Escape", () => {
    const onDismissSidebar = vi.fn();
    render(
      <AppShell {...slots} sidebarOverlay sidebarOpen onDismissSidebar={onDismissSidebar}>
        <main>Messages</main>
      </AppShell>,
    );

    const dialog = screen.getByRole("dialog", { name: "Conversations" });
    expect(dialog).toHaveAttribute("aria-modal", "true");

    fireEvent.click(screen.getByRole("button", { name: "Close conversations" }));
    expect(onDismissSidebar).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(onDismissSidebar).toHaveBeenCalledTimes(2);
  });

  it("hides a closed panel and draws no backdrop for it", () => {
    render(
      <AppShell {...slots} sidebarOverlay sidebarOpen={false}>
        <main>Messages</main>
      </AppShell>,
    );

    expect(screen.queryByRole("button", { name: "Close conversations" })).toBeNull();
    expect(screen.queryByText("Conversations list")).not.toBeVisible();
  });

  it("folds the activity column into a toggle that opens it without a dialog", () => {
    const { container } = render(
      <AppShell {...slots} panel={<p>Activity content</p>}>
        <main>Messages</main>
      </AppShell>,
    );

    const toggle = screen.getByRole("button", { name: "Activity" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(container.querySelector(".shell")).toHaveAttribute("data-activity-open", "false");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(container.querySelector(".shell")).toHaveAttribute("data-activity-open", "true");
    expect(screen.getByRole("complementary", { name: "Activity" })).toContainElement(
      screen.getByText("Activity content"),
    );
    expect(toggle).toHaveAttribute("aria-controls", screen.getByRole("complementary", { name: "Activity" }).id);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("draws no activity toggle on a screen without an activity column", () => {
    render(
      <AppShell {...slots}>
        <main>Messages</main>
      </AppShell>,
    );

    expect(screen.queryByRole("button", { name: "Activity" })).toBeNull();
    expect(screen.queryByRole("complementary", { name: "Activity" })).toBeNull();
  });
});
