import { fireEvent, render, screen } from "@testing-library/react";

import { ApprovalDock } from "../components/ApprovalDock";

describe("shared decision block Web parity", () => {
  it("keeps the explicit safe approval denial on Escape, now that there is no backdrop to click", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="danger" onDecide={onDecide} />);

    expect(document.querySelector(".modal-backdrop")).toBeNull();
    fireEvent.keyDown(screen.getByTestId("approval"), { key: "Escape" });

    expect(onDecide).toHaveBeenCalledOnce();
    expect(onDecide).toHaveBeenCalledWith({ allow: false });
  });

  it("is not answered by a click on the page around it", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="danger" onDecide={onDecide} />);

    fireEvent.click(document.body);
    fireEvent.click(screen.getByTestId("approval"));

    expect(onDecide).not.toHaveBeenCalled();
  });
});
