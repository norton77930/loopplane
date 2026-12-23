import { act, fireEvent, render, screen, within } from "@testing-library/react";

import type { SessionSummary } from "../api/types";
import { Sidebar } from "../components/Sidebar";
import { I18nProvider } from "../i18n/i18n";

const session = (over: Partial<SessionSummary> = {}): SessionSummary => ({
  session_id: "s1",
  label: null,
  last_active_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  ...over,
});

describe("Sidebar", () => {
  it("exposes session navigation and a clearly named primary action", () => {
    render(
      <Sidebar sessions={[]} activeId={null} onOpen={() => undefined} onNew={() => undefined} />,
    );

    expect(screen.getByRole("navigation", { name: "Conversations" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New conversation" })).toBeInTheDocument();
  });

  it("shows an empty state and a new-chat affordance", () => {
    const onNew = vi.fn();
    render(
      <Sidebar sessions={[]} activeId={null} onOpen={() => undefined} onNew={onNew} />,
    );
    expect(screen.getByText("No conversations yet")).toBeInTheDocument();
    fireEvent.click(screen.getByText("New conversation"));
    expect(onNew).toHaveBeenCalled();
  });

  it("shows a title (label, with a short-id fallback), grouped by recency", () => {
    const onOpen = vi.fn();
    render(
      <Sidebar
        sessions={[
          session({ session_id: "abcdef123456", label: "My Chat" }),
          session({ session_id: "raw1", label: null }),
        ]}
        activeId={null}
        onOpen={onOpen}
        onNew={() => undefined}
      />,
    );
    expect(screen.getByText("My Chat")).toBeInTheDocument(); // label as title
    expect(screen.getByText("raw1")).toBeInTheDocument(); // short-id fallback
    expect(screen.getByText("Today")).toBeInTheDocument(); // recency group
    fireEvent.click(screen.getByText("My Chat"));
    expect(onOpen).toHaveBeenCalledWith("abcdef123456");
  });

  it("renames a session via the overflow menu (Enter saves)", () => {
    const onRename = vi.fn();
    render(
      <Sidebar
        sessions={[session({ label: "Old" })]}
        activeId={null}
        onOpen={() => undefined}
        onNew={() => undefined}
        onRename={onRename}
      />,
    );
    fireEvent.click(screen.getByLabelText("Conversation menu"));
    fireEvent.click(screen.getByText("Rename"));
    const input = screen.getByLabelText("Rename conversation");
    fireEvent.change(input, { target: { value: "New Name" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onRename).toHaveBeenCalledWith("s1", "New Name");
  });

  describe("searching", () => {
    function renderSearch(onSearch = vi.fn(), sessions: SessionSummary[] = [session({ label: "Alpha" })]) {
      render(
        <Sidebar
          sessions={sessions}
          activeId="s9"
          onOpen={() => undefined}
          onNew={() => undefined}
          onSearch={onSearch}
        />,
      );
      return onSearch;
    }

    it("says nothing about results until something is typed", () => {
      renderSearch();
      expect(screen.getByTestId("search-status")).toHaveTextContent("");
      expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
    });

    it("states how many conversations match in a live region, so a missing open one is explained", () => {
      renderSearch(vi.fn(), [session({ session_id: "a", label: "Alpha" }), session({ session_id: "b", label: "Alps" })]);
      fireEvent.change(screen.getByLabelText("Search conversations"), { target: { value: "alp" } });

      const status = screen.getByTestId("search-status");
      expect(status).toHaveAttribute("aria-live", "polite");
      expect(status).toHaveTextContent("2 results");
    });

    it("uses the singular and the empty wording", () => {
      const { rerender } = render(
        <Sidebar sessions={[session()]} activeId={null} onOpen={() => undefined} onNew={() => undefined} onSearch={() => undefined} />,
      );
      fireEvent.change(screen.getByLabelText("Search conversations"), { target: { value: "x" } });
      expect(screen.getByTestId("search-status")).toHaveTextContent("1 result");
      rerender(
        <Sidebar sessions={[]} activeId={null} onOpen={() => undefined} onNew={() => undefined} onSearch={() => undefined} />,
      );
      expect(screen.getByTestId("search-status")).toHaveTextContent("0 results");
      expect(screen.queryByText("No conversations yet")).toBeNull();
    });

    it("reads in Chinese", () => {
      localStorage.setItem("loopplane-locale", "zh-TW");
      render(
        <I18nProvider>
          <Sidebar
            sessions={[session({ session_id: "a", label: "A1" }), session({ session_id: "b", label: "B2" })]}
            activeId={null}
            onOpen={() => undefined}
            onNew={() => undefined}
            onSearch={() => undefined}
            onBulkDelete={() => undefined}
          />
        </I18nProvider>,
      );
      fireEvent.change(screen.getByLabelText("搜尋對話"), { target: { value: "x" } });
      expect(screen.getByTestId("search-status")).toHaveTextContent("2 個結果");
      expect(screen.getByRole("button", { name: "清除搜尋" })).toBeInTheDocument();
      fireEvent.click(screen.getByLabelText("選取 A1"));
      expect(screen.getByRole("button", { name: "刪除所選（1）" })).toBeInTheDocument();
      localStorage.clear();
    });

    it("keeps the open conversation findable, apart from the results, when the search leaves it out", () => {
      const onOpen = vi.fn();
      const open = session({ session_id: "s9", label: "The open one" });
      const other = session({ session_id: "a", label: "Alpha" });
      const props = { activeId: "s9", onOpen, onNew: () => undefined, onSearch: () => undefined };
      const { rerender } = render(<Sidebar sessions={[open, other]} {...props} />);
      fireEvent.change(screen.getByLabelText("Search conversations"), { target: { value: "alp" } });
      // The host replaces the list with the matches, which leave the open conversation out.
      rerender(<Sidebar sessions={[other]} {...props} />);

      const current = screen.getByRole("group", { name: "Current conversation" });
      const row = within(current).getByRole("button", { name: "The open one" });
      expect(row).toHaveAttribute("aria-current", "true");
      expect(current.compareDocumentPosition(screen.getByTestId("sessions")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(screen.getByTestId("search-status")).toHaveTextContent("1 result");
      expect(screen.getByRole("button", { name: "Clear search" })).toBeInTheDocument();
      fireEvent.click(row);
      expect(onOpen).toHaveBeenCalledWith("s9");

      // Among the matches, or with no search at all, it is not shown twice.
      rerender(<Sidebar sessions={[open, other]} {...props} />);
      expect(screen.queryByRole("group", { name: "Current conversation" })).toBeNull();
    });

    it("keeps the open conversation when nothing matches, and names it in Chinese", () => {
      localStorage.setItem("loopplane-locale", "zh-TW");
      const open = session({ session_id: "s9", label: "開著的" });
      const props = { activeId: "s9", onOpen: () => undefined, onNew: () => undefined, onSearch: () => undefined };
      const { rerender } = render(<I18nProvider><Sidebar sessions={[open]} {...props} /></I18nProvider>);
      fireEvent.change(screen.getByLabelText("搜尋對話"), { target: { value: "zzz" } });
      rerender(<I18nProvider><Sidebar sessions={[]} {...props} /></I18nProvider>);

      const current = screen.getByRole("group", { name: "目前的對話" });
      expect(within(current).getByRole("button", { name: "開著的" })).toHaveAttribute("aria-current", "true");
      expect(screen.getByTestId("search-status")).toHaveTextContent("0 個結果");
      localStorage.clear();
    });

    it("clears the query and reloads the full list from a Clear button", () => {
      const onSearch = renderSearch();
      const input = screen.getByLabelText("Search conversations") as HTMLInputElement;
      fireEvent.change(input, { target: { value: "alp" } });
      fireEvent.click(screen.getByRole("button", { name: "Clear search" }));

      expect(input.value).toBe("");
      expect(onSearch).toHaveBeenLastCalledWith("");
      expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
      expect(document.activeElement).toBe(input);
    });
  });

  describe("renaming in a row that can be selected", () => {
    // The Web app passes onBulkDelete, so every row starts with a checkbox <input>.
    function renderRenamable(onRename = vi.fn()) {
      render(
        <Sidebar
          sessions={[session({ session_id: "s1", label: "Old" }), session({ session_id: "s2", label: "Other" })]}
          activeId="s1"
          onOpen={() => undefined}
          onNew={() => undefined}
          onRename={onRename}
          onDelete={() => undefined}
          onBulkDelete={() => undefined}
          onToggleStar={() => undefined}
        />,
      );
      fireEvent.click(screen.getAllByLabelText("Conversation menu")[0]);
      fireEvent.click(screen.getByText("Rename"));
      return onRename;
    }

    it("puts the input in place of the title, in the same row, with the focus in it", () => {
      renderRenamable();
      const input = screen.getByLabelText("Rename conversation");
      const row = input.closest("li") as HTMLElement;
      expect(within(row).getByRole("checkbox", { name: "select Old" })).toBeInTheDocument();
      expect(screen.getAllByRole("listitem").filter((item) => item.classList.contains("session-item"))).toHaveLength(2);
      expect(document.activeElement).toBe(input);
    });

    it("uses the whole row for the title: only the checkbox stays beside the input", () => {
      renderRenamable();
      const input = screen.getByLabelText("Rename conversation");
      const row = input.closest("li") as HTMLElement;
      const actions = row.querySelector(".conversation-actions") as HTMLElement;
      expect(Array.from(row.children)).toEqual([input, actions]);
      expect(Array.from(actions.children)).toEqual([within(row).getByRole("checkbox").closest("label")]);
      expect(within(row).queryByRole("button")).toBeNull();
    });

    it("keeps the row as tall as it was, so the rows below do not move", () => {
      render(
        <Sidebar sessions={[session({ label: "A long title" })]} activeId={null} onOpen={() => undefined} onNew={() => undefined} onRename={() => undefined} />,
      );
      const row = screen.getByRole("button", { name: "A long title" }).closest("li") as HTMLElement;
      // jsdom has no layout: a title on two lines makes a row this tall.
      row.getBoundingClientRect = () => ({ height: 70.45 }) as DOMRect;
      fireEvent.click(screen.getByLabelText("Conversation menu"));
      fireEvent.click(screen.getByText("Rename"));
      // To the fraction: a height rounded to whole pixels still moves the rows below.
      expect(row.style.minHeight).toBe("70.45px");

      fireEvent.keyDown(screen.getByLabelText("Rename conversation"), { key: "Escape" });
      expect(row.style.minHeight).toBe("");
    });

    it("selects the whole title but leaves the caret at its start, so the start stays in view", () => {
      renderRenamable();
      const input = screen.getByLabelText("Rename conversation") as HTMLInputElement;
      expect(input.value).toBe("Old");
      expect(input.selectionStart).toBe(0);
      expect(input.selectionEnd).toBe(3);
      expect(input.selectionDirection).toBe("backward");
      expect(input.scrollLeft).toBe(0);
    });

    it("brings the star and the menu back when the rename ends", () => {
      renderRenamable();
      fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
      const row = screen.getByRole("button", { name: "Old" }).closest("li") as HTMLElement;
      expect(within(row).getByRole("button", { name: "Conversation menu" })).toBeInTheDocument();
    });

    it("cancels on Escape pressed where the focus is", () => {
      const onRename = renderRenamable();
      fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
      expect(screen.queryByLabelText("Rename conversation")).toBeNull();
      expect(screen.getByRole("button", { name: "Old" })).toBeInTheDocument();
      expect(onRename).not.toHaveBeenCalled();
    });

    it("saves on Enter, and closes when the focus moves to anything else", () => {
      const onRename = renderRenamable();
      fireEvent.change(screen.getByLabelText("Rename conversation"), { target: { value: "New Name" } });
      fireEvent.keyDown(document.activeElement as Element, { key: "Enter" });
      expect(onRename).toHaveBeenCalledWith("s1", "New Name");
      expect(screen.queryByLabelText("Rename conversation")).toBeNull();

      fireEvent.click(screen.getAllByLabelText("Conversation menu")[0]);
      fireEvent.click(screen.getByText("Rename"));
      // Opening the other row's menu (the renaming row hides its own) moves the focus there;
      // the rename is dropped, not saved.
      act(() => screen.getByLabelText("Conversation menu").focus());
      expect(screen.queryByLabelText("Rename conversation")).toBeNull();
      expect(onRename).toHaveBeenCalledTimes(1);
    });
  });

  describe("selecting several", () => {
    it("names how many are selected, and sits after the list so it cannot push the rows down", () => {
      render(
        <Sidebar
          sessions={[session({ session_id: "a", label: "A1" }), session({ session_id: "b", label: "B2" })]}
          activeId={null}
          onOpen={() => undefined}
          onNew={() => undefined}
          onBulkDelete={() => undefined}
        />,
      );
      expect(screen.queryByRole("button", { name: /Delete selected/ })).toBeNull();

      fireEvent.click(screen.getByLabelText("select A1"));
      fireEvent.click(screen.getByLabelText("select B2"));
      const button = screen.getByRole("button", { name: "Delete selected (2)" });
      const list = screen.getByTestId("sessions");
      expect(list.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });
  });

  describe("deleting a conversation", () => {
    function renderDeletable(extra: { onDelete?: (id: string) => void } = {}) {
      const onDelete = extra.onDelete ?? vi.fn();
      render(
        <Sidebar
          sessions={[session({ label: "Alpha" })]}
          activeId={null}
          onOpen={() => undefined}
          onNew={() => undefined}
          onDelete={onDelete}
        />,
      );
      fireEvent.click(screen.getByLabelText("Conversation menu"));
      fireEvent.click(screen.getByText("Delete"));
      return onDelete;
    }

    it("asks in the product's own dialog, naming the conversation, and raises no native dialog", () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
      const onDelete = renderDeletable();

      const dialog = screen.getByRole("dialog", { name: "Delete this conversation?" });
      expect(dialog).toHaveTextContent("Alpha");
      expect(confirm).not.toHaveBeenCalled();
      expect(onDelete).not.toHaveBeenCalled();

      fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
      expect(onDelete).toHaveBeenCalledWith("s1");
      expect(screen.queryByRole("dialog")).toBeNull();
      confirm.mockRestore();
    });

    it("starts on Cancel, so a stray Enter does not delete", () => {
      renderDeletable();

      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));
    });

    it("cancels with the button or Escape, and gives focus back to the row's menu", () => {
      const onDelete = renderDeletable();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(document.activeElement).toBe(screen.getByLabelText("Conversation menu"));

      fireEvent.click(screen.getByLabelText("Conversation menu"));
      fireEvent.click(screen.getByText("Delete"));
      fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(document.activeElement).toBe(screen.getByLabelText("Conversation menu"));
      expect(onDelete).not.toHaveBeenCalled();
    });

    it("reads in Chinese", () => {
      localStorage.setItem("loopplane-locale", "zh-TW");
      render(
        <I18nProvider>
          <Sidebar
            sessions={[session({ label: "Alpha" })]}
            activeId={null}
            onOpen={() => undefined}
            onNew={() => undefined}
            onDelete={() => undefined}
          />
        </I18nProvider>,
      );
      fireEvent.click(screen.getByLabelText("對話選單"));
      fireEvent.click(screen.getByText("刪除"));

      const dialog = screen.getByRole("dialog", { name: "確定刪除這個對話？" });
      expect(dialog).toHaveTextContent("「Alpha」將被刪除，無法復原。");
      expect(within(dialog).getByRole("button", { name: "取消" })).toBeInTheDocument();
      localStorage.clear();
    });
  });
});
