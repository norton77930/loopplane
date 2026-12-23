import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SessionSidebar } from "../components/SessionSidebar";
import { DesktopI18nProvider } from "../i18n";

const noop = () => undefined;

function sidebar(props: Partial<Parameters<typeof SessionSidebar>[0]> = {}) {
  return render(
    <DesktopI18nProvider>
    <SessionSidebar
      sessions={[
        { session_id: "s1", title: "Fix the CI failure", starred: true },
        { session_id: "s2", title: "Explain the gateway", starred: false },
        { session_id: "s3", title: "Read the audit log", starred: false },
      ]}
      workspaces={[{ id: "w1", label: "loopplane", availability: "available", actions: [] }]}
      selectedWorkspaceId="w1"
      onSelectSession={noop}
      onNewSession={noop}
      onToggleStar={noop}
      onDeleteSession={noop}
      onForkSession={noop}
      onBindWorkspace={noop}
      onRelinkWorkspace={noop}
      onSelectWorkspace={noop}
      {...props}
    />
    </DesktopI18nProvider>,
  );
}

const hours = (date: Date) =>
  `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;

describe("SessionSidebar conversation list (T038/T045, redesign #73)", () => {
  it("fires the row actions and keeps the labelled list", () => {
    const onSelectSession = vi.fn();
    const onToggleStar = vi.fn();
    const onDeleteSession = vi.fn();
    const onForkSession = vi.fn();
    sidebar({ activeSessionId: "s1", onSelectSession, onToggleStar, onDeleteSession, onForkSession });

    expect(screen.getByTestId("session-list").textContent).toContain("Fix the CI failure");

    fireEvent.click(screen.getByRole("button", { name: /Explain the gateway/ }));
    expect(onSelectSession).toHaveBeenCalledWith("s2");

    fireEvent.click(screen.getByLabelText("Unstar conversation"));
    expect(onToggleStar).toHaveBeenCalledWith("s1", false);

    fireEvent.click(screen.getAllByLabelText("Fork conversation")[1]!);
    expect(onForkSession).toHaveBeenCalledWith("s2");

    fireEvent.click(screen.getAllByLabelText("Delete conversation")[0]!);
    expect(onDeleteSession).toHaveBeenCalledWith("s1");
  });

  it("marks the open conversation as current", () => {
    sidebar({ activeSessionId: "s2" });

    expect(screen.getByRole("button", { name: /Explain the gateway/ })).toHaveAttribute(
      "aria-current",
      "true",
    );
    expect(screen.getByRole("button", { name: /Read the audit log/ })).not.toHaveAttribute(
      "aria-current",
    );
  });

  it("keeps the group headings inside the one labelled list", () => {
    // `Find-UniqueElement` in the packaged smoke fails unless exactly one list
    // carries this name, so headings are rows rather than separate lists.
    sidebar();

    expect(screen.getAllByRole("list", { name: "LoopPlane smoke session list" })).toHaveLength(1);
  });

  it("keeps the new-conversation button the packaged smoke looks for", () => {
    const onNewSession = vi.fn();
    sidebar({ onNewSession });

    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke new session" }));
    expect(onNewSession).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "LoopPlane smoke new session" })).toHaveTextContent(
      "New conversation",
    );
  });

  describe("grouped by when the conversation was last active", () => {
    const now = Date.now();
    const DAY = 24 * 60 * 60 * 1000;
    const notes = {
      s1: { at: now, state: "completed" as const, folder: "loopplane" },
      s2: { at: now - DAY, state: "failed" as const },
      s3: { at: now - 5 * DAY, state: "limited" as const, folder: "notes" },
    };

    it("puts each conversation under Today, Yesterday or Earlier, in that order", () => {
      sidebar({ notes });

      const list = screen.getByTestId("session-list");
      const headings = within(list)
        .getAllByRole("presentation")
        .map((heading) => heading.textContent);
      expect(headings).toEqual(["Today", "Yesterday", "Earlier"]);
      const text = list.textContent ?? "";
      expect(text.indexOf("Fix the CI failure")).toBeLessThan(text.indexOf("Explain the gateway"));
      expect(text.indexOf("Explain the gateway")).toBeLessThan(text.indexOf("Read the audit log"));
    });

    it("shows each row's state word, folder label and time", () => {
      sidebar({ notes });

      const today = screen.getByRole("button", { name: /Fix the CI failure/ });
      expect(within(today).getByText("Completed")).toBeInTheDocument();
      expect(within(today).getByText("loopplane")).toHaveClass("folder-label");
      expect(within(today).getByText(hours(new Date(notes.s1.at)))).toBeInTheDocument();

      const yesterday = screen.getByRole("button", { name: /Explain the gateway/ });
      expect(within(yesterday).getByText("Failed")).toBeInTheDocument();
      expect(yesterday.querySelector(".folder-label")).toBeNull();

      const earlier = screen.getByRole("button", { name: /Read the audit log/ });
      expect(within(earlier).getByText("Stopped at a limit")).toBeInTheDocument();
      expect(within(earlier).getByText("notes")).toHaveClass("folder-label");
    });

    it("shows the open conversation's live state over the one last noted", () => {
      sidebar({ notes, activeSessionId: "s1", activeRunState: "tool" });

      const open = screen.getByRole("button", { name: /Fix the CI failure/ });
      expect(within(open).getByText("Running a tool")).toBeInTheDocument();
      expect(within(open).queryByText("Completed")).toBeNull();
    });

    it("draws a state mark that is not colour alone: an icon and a word", () => {
      sidebar({ notes });

      const row = screen.getByRole("button", { name: /Explain the gateway/ });
      const mark = row.querySelector(".state-mark");
      expect(mark).toHaveAttribute("data-state", "failed");
      expect(mark?.querySelector("svg")).not.toBeNull();
      expect(within(row).getByText("Failed")).toBeInTheDocument();
    });
  });

  describe("a conversation sent but not opened yet (#109)", () => {
    const row = () => screen.getByText("New conversation", { selector: ".conversation-title" }).closest("li")!;

    it("leads the newest group with its state, marked current, with nothing to press", () => {
      sidebar({ notes: { s2: { at: Date.now(), state: "completed" } }, startingRunState: "streaming" });

      const list = screen.getByTestId("session-list");
      const [heading, first, second] = [...list.children];
      expect(heading).toHaveTextContent("Today");
      expect(first).toBe(row());
      expect(second).toHaveTextContent("Explain the gateway");
      expect(within(row()).getByText("Replying…")).toBeInTheDocument();
      expect(row().querySelector('[aria-current="true"]')).not.toBeNull();
      expect(within(row()).queryAllByRole("button")).toEqual([]);
    });

    it("is found by a search as any other row is", () => {
      sidebar({ startingRunState: "streaming" });
      const search = screen.getByLabelText("Search conversations");

      fireEvent.change(search, { target: { value: "new conv" } });
      expect(row()).toBeInTheDocument();
      fireEvent.change(search, { target: { value: "audit" } });
      expect(screen.queryByText("New conversation", { selector: ".conversation-title" })).toBeNull();
    });
  });

  it("keeps a busy row focusable and does nothing when it is clicked (#108)", () => {
    const onSelectSession = vi.fn();
    sidebar({ busy: true, onSelectSession });

    const row = screen.getByRole("button", { name: /Explain the gateway/ });
    expect(row).toHaveAttribute("aria-disabled", "true");
    row.focus();
    expect(row).toHaveFocus();
    fireEvent.click(row);
    expect(onSelectSession).not.toHaveBeenCalled();
    // What acts on a row is still off.
    expect(screen.getAllByLabelText("Fork conversation")[0]).toBeDisabled();
  });

  it("puts a conversation this device has not seen under Earlier, without a time", () => {
    sidebar();

    const list = screen.getByTestId("session-list");
    expect(
      within(list)
        .getAllByRole("presentation")
        .map((heading) => heading.textContent),
    ).toEqual(["Earlier"]);
    const row = screen.getByRole("button", { name: /Explain the gateway/ });
    expect(row.querySelector(".conversation-time")).toBeNull();
    expect(row.querySelector(".conversation-state")).toBeNull();
  });

  it("filters the list as the user types", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Search conversations"), {
      target: { value: "audit" },
    });

    const list = screen.getByTestId("session-list");
    expect(list.textContent).toContain("Read the audit log");
    expect(list.textContent).not.toContain("Explain the gateway");
  });

  it("says so when a search matches nothing", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Search conversations"), {
      target: { value: "nothing here" },
    });

    expect(screen.getByText("No conversations match")).toBeInTheDocument();
  });

  it("says so when there are no conversations yet", () => {
    sidebar({ sessions: [] });

    expect(screen.getByText("No conversations yet")).toBeInTheDocument();
  });

  it("reaches the new button, the search box and the rows in reading order", () => {
    sidebar();

    const newButton = screen.getByRole("button", { name: "LoopPlane smoke new session" });
    const search = screen.getByLabelText("Search conversations");
    const firstRow = screen.getByRole("button", { name: /Fix the CI failure/ });
    const folder = screen.getByRole("button", { name: "loopplane" });
    const follows = (a: Element, b: Element) =>
      Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(follows(newButton, search)).toBe(true);
    expect(follows(search, firstRow)).toBe(true);
    expect(follows(firstRow, folder)).toBe(true);
  });
});

describe("Folder block (redesign #73)", () => {
  const folders = [
    { id: "w1", label: "notes-demo", availability: "available", actions: [] },
    { id: "w2", label: "Docs", availability: "relink_required", actions: ["relink"] },
    { id: "w3", label: "old-site", availability: "missing", actions: [] },
  ];

  it("lists each folder with its state in words and a mark that is not colour alone", () => {
    sidebar({ workspaces: folders, selectedWorkspaceId: "w1" });

    const block = screen.getByRole("region", { name: "Folders" });
    const rows = within(block).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]!).getByText("Ready")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("Moved")).toBeInTheDocument();
    expect(within(rows[2]!).getByText("Missing")).toBeInTheDocument();
    expect(rows[2]).toHaveAttribute("data-availability", "missing");
    expect(rows[2]!.querySelector(".folder-status")).toHaveAttribute("data-missing", "true");
    expect(rows[0]!.querySelector(".folder-status")).toHaveAttribute("data-missing", "false");
    expect(within(rows[2]!).getByText("✕")).toHaveAttribute("aria-hidden", "true");
    expect(screen.queryByText("relink_required")).not.toBeInTheDocument();
  });

  it("marks the folder the next run uses and selects another on click", () => {
    const onSelectWorkspace = vi.fn();
    sidebar({ workspaces: folders, selectedWorkspaceId: "w1", onSelectWorkspace });

    expect(screen.getByRole("button", { name: "notes-demo" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("button", { name: "Docs" })).not.toHaveAttribute("aria-current");

    fireEvent.click(screen.getByRole("button", { name: "Docs" }));
    expect(onSelectWorkspace).toHaveBeenCalledWith("w2");
  });

  it("offers Relink for a moved folder and for a missing one, not for a ready one (#32)", () => {
    const onRelinkWorkspace = vi.fn();
    sidebar({ workspaces: folders, onRelinkWorkspace, onRemove: noop });

    const rows = within(screen.getByTestId("workspace-list")).getAllByRole("listitem");
    expect(within(rows[0]!).queryByText("Relink…")).toBeNull();
    fireEvent.click(within(rows[1]!).getByText("Relink…"));
    expect(onRelinkWorkspace).toHaveBeenLastCalledWith("w2");
    // The folder that is missing offers Relink as well as Remove, as the banner does.
    expect(within(rows[2]!).getByText("Remove")).toBeInTheDocument();
    fireEvent.click(within(rows[2]!).getByText("Relink…"));
    expect(onRelinkWorkspace).toHaveBeenLastCalledWith("w3");
  });

  it("binds another folder", () => {
    const onBindWorkspace = vi.fn();
    sidebar({ onBindWorkspace });

    fireEvent.click(screen.getByRole("button", { name: /Bind a folder…/ }));
    expect(onBindWorkspace).toHaveBeenCalledTimes(1);
  });

  it("does not render absolute paths", () => {
    const { container } = sidebar({ workspaces: folders });

    expect(container.textContent).not.toMatch(/[A-Za-z]:\\/);
    expect(container.textContent).not.toContain("/Users/");
    expect(container.textContent).not.toContain("C:\\");
  });

  it("offers Backup and restore only where the host wires it", () => {
    const onOpenBackup = vi.fn();
    const { unmount } = sidebar();
    expect(screen.queryByRole("button", { name: "Backup and restore" })).toBeNull();
    unmount();

    sidebar({ onOpenBackup });
    fireEvent.click(screen.getByRole("button", { name: "Backup and restore" }));
    expect(onOpenBackup).toHaveBeenCalledTimes(1);
  });

  it("names the folder state in words rather than the enum", () => {
    sidebar({
      workspaces: [{ id: "w1", label: "loopplane", availability: "relink_required", actions: [] }],
    });

    expect(screen.getByText("Moved")).toBeInTheDocument();
    expect(screen.queryByText("relink_required")).not.toBeInTheDocument();
  });
});

describe("Remove beside each folder (096 US2, T019)", () => {
  const folders = [
    { id: "w1", label: "notes-demo", availability: "available", actions: [] },
    { id: "w2", label: "Docs", availability: "relink_required", actions: ["relink"] },
  ];

  function withFolders(props: Partial<Parameters<typeof SessionSidebar>[0]> = {}) {
    return sidebar({ sessions: [], workspaces: folders, selectedWorkspaceId: "w1", onRemove: noop, ...props });
  }

  it("puts a Remove control on every folder row, named after the folder", () => {
    withFolders();

    const rows = within(screen.getByTestId("workspace-list")).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]!).getByRole("button", { name: "Remove folder notes-demo" })).toHaveTextContent("Remove");
    expect(within(rows[1]!).getByRole("button", { name: "Remove folder Docs" })).toHaveTextContent("Remove");
  });

  it("sits in the same row as the relink control", () => {
    withFolders();

    const row = screen.getByRole("button", { name: "Remove folder Docs" }).closest("li")!;
    expect(within(row).getByText("Relink…")).toBeInTheDocument();
  });

  it("calls onRemove with the folder's id", () => {
    const onRemove = vi.fn();
    withFolders({ onRemove });

    fireEvent.click(screen.getByRole("button", { name: "Remove folder Docs" }));

    expect(onRemove).toHaveBeenCalledTimes(1);
    expect(onRemove).toHaveBeenCalledWith("w2");
  });

  it("cannot be chosen while a run is in progress", () => {
    const onRemove = vi.fn();
    withFolders({ busy: true, onRemove });

    const buttons = screen.getAllByRole("button", { name: /^Remove folder / });
    expect(buttons).toHaveLength(2);
    for (const button of buttons) {
      expect(button).toBeDisabled();
      fireEvent.click(button);
    }
    expect(onRemove).not.toHaveBeenCalled();
  });

  it("keeps the empty text and the bind control when no folder is left", () => {
    withFolders({ workspaces: [], selectedWorkspaceId: null });

    expect(screen.getByText("No folders bound")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Bind a folder…/ })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /^Remove folder / })).toBeNull();
  });
});

describe("Folder names in the folder block (096 US3, T029)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  function showing(label: string, locale: "en" | "zh-TW") {
    localStorage.setItem("loopplane-locale", locale);
    return render(
      <DesktopI18nProvider>
        <SessionSidebar
          sessions={[]}
          workspaces={[{ id: "w1", label, availability: "available", actions: [] }]}
          selectedWorkspaceId="w1"
          onSelectSession={noop}
          onNewSession={noop}
          onToggleStar={noop}
          onDeleteSession={noop}
          onForkSession={noop}
          onBindWorkspace={noop}
          onRelinkWorkspace={noop}
          onSelectWorkspace={noop}
          onRemove={noop}
        />
      </DesktopI18nProvider>,
    );
  }

  it.each(["en", "zh-TW"] as const)("shows a folder's own name in the list and the Remove name (%s)", (locale) => {
    showing("notes-demo", locale);

    expect(screen.getByTestId("workspace-list").textContent).toContain("notes-demo");
    expect(
      screen.getByRole("button", {
        name: locale === "en" ? "Remove folder notes-demo" : "移除資料夾 notes-demo",
      }),
    ).toBeInTheDocument();
  });

  it.each([
    ["en", "Folder"],
    ["zh-TW", "資料夾"],
  ] as const)("shows the stored generic label in the window's language (%s)", (locale, shown) => {
    showing("Workspace", locale);

    const name = within(screen.getByTestId("workspace-list")).getByRole("button", { name: shown });
    expect(name).toBeInTheDocument();
    expect(screen.queryByText("Workspace")).toBeNull();
    expect(screen.queryByText("工作區")).toBeNull();
  });

  it("shows only an exact match of the generic label that way", () => {
    showing("workspace", "zh-TW");

    expect(screen.getByTestId("workspace-list").textContent).toContain("workspace");
  });

  it("shortens a long name on screen and keeps the whole of it as title and for assistive technology", () => {
    const long = "a-very-long-folder-name-that-would-not-fit-in-the-sidebar-at-all";
    showing(long, "en");

    const row = screen.getByTestId("workspace-list").querySelector(".folder-row")!;
    const shown = row.querySelector(".folder-name-text [aria-hidden='true']")!;
    expect(shown.textContent!.length).toBeLessThan(long.length);
    expect(shown.textContent).toMatch(/…$/);
    expect(row.querySelector(`[title="${long}"]`)).not.toBeNull();
    // The full name is read by assistive technology and is the Remove name.
    expect(row.textContent).toContain(long);
    expect(screen.getByRole("button", { name: `Remove folder ${long}` })).toBeInTheDocument();
    expect(
      within(screen.getByTestId("workspace-list")).getByRole("button", {
        name: new RegExp(`^${long}`),
      }),
    ).toBeInTheDocument();
  });
});

describe("a conversation with no stored title (#62)", () => {
  const untitled = [
    { session_id: "0123456789abcdef", title: null },
    { session_id: "fedcba9876543210", title: "  " },
  ];

  it.each([
    ["en", "New conversation"],
    ["zh-TW", "新對話"],
  ])("is named in the window's language, never by the start of its id (%s)", (locale, word) => {
    localStorage.setItem("loopplane-locale", locale);
    sidebar({ sessions: untitled });

    const list = screen.getByTestId("session-list");
    expect(list.textContent).not.toContain("01234567");
    expect(list.textContent).not.toContain("fedcba98");
    expect(within(list).getAllByText(word)).toHaveLength(2);
    localStorage.clear();
  });
});
