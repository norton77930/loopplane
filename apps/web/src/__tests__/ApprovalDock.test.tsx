import { ApprovalDock } from "@loopplane/cowork-presentation";
import { fireEvent, render, screen } from "@testing-library/react";

describe("ApprovalDock", () => {
  it("emits allow-once, deny, and allow-for-this-conversation", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="danger" onDecide={onDecide} />);

    fireEvent.click(screen.getByText("Allow"));
    expect(onDecide).toHaveBeenCalledWith({ allow: true, scope: "once" });

    fireEvent.click(screen.getByText("Deny"));
    expect(onDecide).toHaveBeenCalledWith({ allow: false });

    fireEvent.click(screen.getByText("Allow for this conversation"));
    expect(onDecide).toHaveBeenCalledWith({ allow: true, scope: "session" });
  });

  it("denies on Escape (the safe default — never an implicit allow)", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="danger" onDecide={onDecide} />);
    fireEvent.keyDown(screen.getByTestId("approval"), { key: "Escape" });
    expect(onDecide).toHaveBeenCalledWith({ allow: false });
  });

  it("is not a modal: no backdrop to click away, and a click on the page decides nothing", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="danger" onDecide={onDecide} />);

    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(document.body);

    expect(onDecide).not.toHaveBeenCalled();
  });
});
