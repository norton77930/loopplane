import { QuestionDock } from "@loopplane/cowork-presentation";
import { fireEvent, render, screen } from "@testing-library/react";

describe("QuestionDock", () => {
  it("submits a single selected option", () => {
    const onAnswer = vi.fn();
    render(<QuestionDock prompt="Pick one" options={["A", "B"]} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByRole("checkbox", { name: "A" }));
    fireEvent.click(screen.getByText("Send"));
    expect(onAnswer).toHaveBeenCalledWith(["A"]);
  });

  it("submits multiple selected options together", () => {
    const onAnswer = vi.fn();
    render(<QuestionDock prompt="Pick some" options={["A", "B", "C"]} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByRole("checkbox", { name: "A" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "C" }));
    fireEvent.click(screen.getByText("Send"));
    expect(onAnswer).toHaveBeenCalledWith(["A", "C"]);
  });

  it("falls back to a free-text field when there are no options", () => {
    const onAnswer = vi.fn();
    render(<QuestionDock prompt="Why?" options={[]} onAnswer={onAnswer} />);
    fireEvent.change(screen.getByLabelText("Your answer"), { target: { value: "because" } });
    fireEvent.click(screen.getByText("Send"));
    expect(onAnswer).toHaveBeenCalledWith(["because"]);
  });

  it("dismisses without answering on Escape, and not on a click elsewhere on the page", () => {
    const onAnswer = vi.fn();
    const onClose = vi.fn();
    render(<QuestionDock prompt="Pick one" options={["A", "B"]} onAnswer={onAnswer} onClose={onClose} />);

    fireEvent.click(document.body);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(screen.getByTestId("question"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledOnce();
    expect(onAnswer).not.toHaveBeenCalled();
  });

  it("does not answer an option question until at least one option is selected", () => {
    const onAnswer = vi.fn();
    render(<QuestionDock prompt="Pick one" options={["A", "B"]} onAnswer={onAnswer} />);

    fireEvent.click(screen.getByText("Send"));

    expect(onAnswer).not.toHaveBeenCalled();
  });
});
