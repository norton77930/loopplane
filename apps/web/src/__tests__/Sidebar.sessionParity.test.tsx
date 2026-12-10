import { fireEvent, render, screen, within } from "@testing-library/react";

import type { SessionSummary } from "../api/types";
import { Sidebar } from "../components/Sidebar";

const session = (over: Partial<SessionSummary> = {}): SessionSummary => ({
  session_id: "s1",
  label: "Alpha",
  last_active_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  starred: false,
  ...over,
});

describe("Sidebar session parity controls", () => {
  it("keeps the selection when the bulk delete is cancelled", () => {
    const onBulkDelete = vi.fn();
    render(
      <Sidebar
        sessions={[session()]}
        activeId={null}
        onOpen={() => undefined}
        onNew={() => undefined}
        onBulkDelete={onBulkDelete}
      />,
    );
    fireEvent.click(screen.getByLabelText("select Alpha"));
    fireEvent.click(screen.getByRole("button", { name: /^Delete selected \(\d+\)$/ }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onBulkDelete).not.toHaveBeenCalled();
    expect(screen.getByLabelText("select Alpha")).toBeChecked();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Delete selected \(\d+\)$/ }));
  });

  it("toggles star state, searches sessions, and bulk deletes selected rows", () => {
    const onToggleStar = vi.fn();
    const onSearch = vi.fn();
    const onBulkDelete = vi.fn();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <Sidebar
        sessions={[
          session({ session_id: "s1", label: "Alpha", starred: false }),
          session({ session_id: "s2", label: "Beta", starred: true }),
        ]}
        activeId={null}
        onOpen={() => undefined}
        onNew={() => undefined}
        onToggleStar={onToggleStar}
        onSearch={onSearch}
        onBulkDelete={onBulkDelete}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Star conversation Alpha" }));
    expect(onToggleStar).toHaveBeenCalledWith("s1", true);

    fireEvent.change(screen.getByLabelText("Search conversations"), {
      target: { value: "beta" },
    });
    expect(onSearch).toHaveBeenCalledWith("beta");

    fireEvent.click(screen.getByLabelText("select Alpha"));
    fireEvent.click(screen.getByLabelText("select Beta"));
    fireEvent.click(screen.getByRole("button", { name: /^Delete selected \(\d+\)$/ }));
    // The product's own dialog asks first; nothing is deleted and no native dialog opens.
    const dialog = screen.getByRole("dialog", { name: "Delete 2 conversations?" });
    expect(confirm).not.toHaveBeenCalled();
    expect(onBulkDelete).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(onBulkDelete).toHaveBeenCalledWith(["s1", "s2"]);
    expect(screen.queryByRole("dialog")).toBeNull();

    confirm.mockRestore();
  });
});
