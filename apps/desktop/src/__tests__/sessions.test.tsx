import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SessionSidebar } from "../components/SessionSidebar";
import { DesktopI18nProvider } from "../i18n";

describe("SessionSidebar (T038/T045)", () => {
  it("renders sessions projects workspaces and fires actions", () => {
    const onSelectSession = vi.fn();
    const onToggleStar = vi.fn();
    const onDeleteSession = vi.fn();
    const onRemoveProject = vi.fn();
    const onRelinkWorkspace = vi.fn();

    render(
      <SessionSidebar
        sessions={[
          { session_id: "s1", title: "First", starred: true },
          { session_id: "s2", title: "Second", starred: false },
        ]}
        projects={[{ id: "p1", label: "Alpha", session_ids: ["s1"] }]}
        workspaces={[
          {
            id: "w1",
            label: "Docs",
            availability: "relink_required",
            actions: ["relink"],
          },
        ]}
        activeSessionId="s1"
        selectedWorkspaceId="w1"
        onSelectSession={onSelectSession}
        onNewSession={() => undefined}
        onToggleStar={onToggleStar}
        onDeleteSession={onDeleteSession}
        onForkSession={() => undefined}
        onCreateProject={() => undefined}
        onRemoveProject={onRemoveProject}
        onBindWorkspace={() => undefined}
        onRelinkWorkspace={onRelinkWorkspace}
        onSelectWorkspace={() => undefined}
      />,
    );

    expect(screen.getByTestId("session-list").textContent).toContain("First");
    expect(screen.getByTestId("project-list").textContent).toContain("Alpha");
    expect(screen.getByText(/Removing a project ungroups/i)).toBeInTheDocument();

    fireEvent.click(screen.getByText("Second"));
    expect(onSelectSession).toHaveBeenCalledWith("s2");

    fireEvent.click(screen.getByLabelText("Unstar session"));
    expect(onToggleStar).toHaveBeenCalledWith("s1", false);

    fireEvent.click(screen.getAllByLabelText("Delete session")[0]!);
    expect(onDeleteSession).toHaveBeenCalledWith("s1");

    fireEvent.click(screen.getByLabelText("Remove project Alpha"));
    expect(onRemoveProject).toHaveBeenCalledWith("p1");

    fireEvent.click(screen.getByText("Relink…"));
    expect(onRelinkWorkspace).toHaveBeenCalledWith("w1");
  });

  it("does not render absolute paths", () => {
    const { container } = render(
      <SessionSidebar
        sessions={[]}
        projects={[]}
        workspaces={[
          { id: "w1", label: "Docs", availability: "available", actions: [] },
        ]}
        onSelectSession={() => undefined}
        onNewSession={() => undefined}
        onToggleStar={() => undefined}
        onDeleteSession={() => undefined}
        onForkSession={() => undefined}
        onCreateProject={() => undefined}
        onRemoveProject={() => undefined}
        onBindWorkspace={() => undefined}
        onRelinkWorkspace={() => undefined}
        onSelectWorkspace={() => undefined}
      />,
    );
    expect(container.textContent).not.toMatch(/[A-Za-z]:\\/);
    expect(container.textContent).not.toContain("/Users/");
    expect(container.textContent).not.toContain("C:\\");
  });

  function sidebar(props: Partial<Parameters<typeof SessionSidebar>[0]> = {}) {
    return render(
      <SessionSidebar
        sessions={[
          { session_id: "s1", title: "Fix the CI failure", starred: true },
          { session_id: "s2", title: "Explain the gateway", starred: false },
          { session_id: "s3", title: "Read the audit log", starred: false },
        ]}
        projects={[]}
        workspaces={[
          { id: "w1", label: "loopplane", availability: "available", actions: [] },
        ]}
        selectedWorkspaceId="w1"
        onSelectSession={() => undefined}
        onNewSession={() => undefined}
        onToggleStar={() => undefined}
        onDeleteSession={() => undefined}
        onForkSession={() => undefined}
        onCreateProject={() => undefined}
        onRemoveProject={() => undefined}
        onBindWorkspace={() => undefined}
        onRelinkWorkspace={() => undefined}
        onSelectWorkspace={() => undefined}
        {...props}
      />,
    );
  }

  it("puts starred sessions above the rest under their own heading", () => {
    sidebar();

    const list = screen.getByTestId("session-list");
    const text = list.textContent ?? "";
    expect(text.indexOf("Starred")).toBeLessThan(text.indexOf("All sessions"));
    expect(text.indexOf("Fix the CI failure")).toBeLessThan(
      text.indexOf("Explain the gateway"),
    );
  });

  it("keeps the group headings inside the one labelled list", () => {
    // `Find-UniqueElement` in the packaged smoke fails unless exactly one list
    // carries this name, so headings are rows rather than separate lists.
    sidebar();

    expect(
      screen.getAllByRole("list", { name: "LoopPlane smoke session list" }),
    ).toHaveLength(1);
  });

  it("filters the list as the user types", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Search sessions"), {
      target: { value: "audit" },
    });

    const list = screen.getByTestId("session-list");
    expect(list.textContent).toContain("Read the audit log");
    expect(list.textContent).not.toContain("Explain the gateway");
  });

  it("says so when a search matches nothing", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Search sessions"), {
      target: { value: "nothing here" },
    });

    expect(screen.getByText("No sessions match")).toBeInTheDocument();
  });

  it("keeps the bound folder and its settings in the footer", () => {
    const onOpenSettings = vi.fn();
    sidebar({ onOpenSettings });

    expect(screen.getByText("⌂ loopplane")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Settings"));
    expect(onOpenSettings).toHaveBeenCalled();
  });

  it("names the workspace state in words rather than the enum", () => {
    sidebar({
      workspaces: [
        { id: "w1", label: "loopplane", availability: "relink_required", actions: [] },
      ],
    });

    expect(screen.getByText("Folder moved")).toBeInTheDocument();
    expect(screen.queryByText("relink_required")).not.toBeInTheDocument();
  });
});

describe("Remove beside each folder (096 US2, T019)", () => {
  const folders = [
    { id: "w1", label: "notes-demo", availability: "available", actions: [] },
    { id: "w2", label: "Docs", availability: "relink_required", actions: ["relink"] },
  ];

  function withFolders(
    props: Partial<Parameters<typeof SessionSidebar>[0]> = {},
  ) {
    return render(
      <SessionSidebar
        sessions={[]}
        projects={[]}
        workspaces={folders}
        selectedWorkspaceId="w1"
        onSelectSession={() => undefined}
        onNewSession={() => undefined}
        onToggleStar={() => undefined}
        onDeleteSession={() => undefined}
        onForkSession={() => undefined}
        onCreateProject={() => undefined}
        onRemoveProject={() => undefined}
        onBindWorkspace={() => undefined}
        onRelinkWorkspace={() => undefined}
        onSelectWorkspace={() => undefined}
        onRemove={() => undefined}
        {...props}
      />,
    );
  }

  it("puts a Remove control on every folder row, named after the folder", () => {
    withFolders();

    const rows = within(screen.getByTestId("workspace-list")).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(
      within(rows[0]!).getByRole("button", { name: "Remove folder notes-demo" }),
    ).toHaveTextContent("Remove");
    expect(
      within(rows[1]!).getByRole("button", { name: "Remove folder Docs" }),
    ).toHaveTextContent("Remove");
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

    expect(screen.getByText("No workspaces bound")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bind a folder…" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /^Remove folder / })).toBeNull();
  });
});

describe("Folder names in the sidebar (096 US3, T029)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  function showing(label: string, locale: "en" | "zh-TW") {
    localStorage.setItem("loopplane-locale", locale);
    return render(
      <DesktopI18nProvider>
        <SessionSidebar
          sessions={[]}
          projects={[]}
          workspaces={[{ id: "w1", label, availability: "available", actions: [] }]}
          selectedWorkspaceId="w1"
          onSelectSession={() => undefined}
          onNewSession={() => undefined}
          onToggleStar={() => undefined}
          onDeleteSession={() => undefined}
          onForkSession={() => undefined}
          onCreateProject={() => undefined}
          onRemoveProject={() => undefined}
          onBindWorkspace={() => undefined}
          onRelinkWorkspace={() => undefined}
          onSelectWorkspace={() => undefined}
          onRemove={() => undefined}
        />
      </DesktopI18nProvider>,
    );
  }

  it.each(["en", "zh-TW"] as const)(
    "shows a folder's own name in the summary, the list and the Remove name (%s)",
    (locale) => {
      showing("notes-demo", locale);

      expect(
        document.querySelector(".workspace-current")?.textContent,
      ).toBe("⌂ notes-demo");
      expect(screen.getByTestId("workspace-list").textContent).toContain("notes-demo");
      const remove = screen.getByRole("button", {
        name: locale === "en" ? "Remove folder notes-demo" : "移除資料夾 notes-demo",
      });
      expect(remove).toBeInTheDocument();
    },
  );

  it.each([
    ["en", "Workspace"],
    ["zh-TW", "工作區"],
  ] as const)("shows the stored generic label in the window's language (%s)", (locale, shown) => {
    showing("Workspace", locale);

    expect(document.querySelector(".workspace-current")?.textContent).toBe(`⌂ ${shown}`);
    expect(screen.getByTestId("workspace-list").textContent).toContain(shown);
    expect(screen.getByRole("button", { name: new RegExp(`${shown}$`) })).toBeInTheDocument();
    expect(screen.queryByText(locale === "en" ? "工作區" : "Workspace", { exact: false })).toBeNull();
  });

  it("shows only an exact match of the generic label that way", () => {
    showing("workspace", "zh-TW");

    expect(document.querySelector(".workspace-current")?.textContent).toBe("⌂ workspace");
  });

  it("shortens a long name on screen and keeps the whole of it as title and for assistive technology", () => {
    const long = "a-very-long-folder-name-that-would-not-fit-in-the-sidebar-at-all";
    showing(long, "en");

    const summary = document.querySelector(".workspace-current")!;
    const shown = summary.querySelector("[aria-hidden='true']")!;
    expect(shown.textContent!.length).toBeLessThan(long.length);
    expect(shown.textContent).toMatch(/…$/);
    expect(summary.querySelector(`[title="${long}"]`)).not.toBeNull();
    // The full name is read by assistive technology and is the Remove name.
    expect(summary.textContent).toContain(long);
    expect(screen.getByRole("button", { name: `Remove folder ${long}` })).toBeInTheDocument();
    expect(
      within(screen.getByTestId("workspace-list")).getByRole("button", {
        name: new RegExp(`^${long}`),
      }),
    ).toBeInTheDocument();
  });
});
