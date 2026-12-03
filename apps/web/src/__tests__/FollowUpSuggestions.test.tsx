import { fireEvent, render, screen } from "@testing-library/react";

import { FollowUpSuggestions } from "../components/FollowUpSuggestions";

describe("FollowUpSuggestions", () => {
  const suggestions = [
    {
      id: "continue",
      reason: "settled" as const,
      text: "Summarize the result and propose next steps.",
    },
  ];

  it("exposes optional proposals as an accessible keyboard-reachable group", () => {
    const onSelect = vi.fn();
    render(
      <FollowUpSuggestions
        suggestions={suggestions}
        onSelect={onSelect}
        onDismiss={() => undefined}
      />,
    );

    const group = screen.getByRole("region", { name: "Optional follow-up suggestions" });
    expect(group).toHaveTextContent("Optional user input");
    const button = screen.getByRole("button", {
      name: "Summarize the result and propose next steps.",
    });
    fireEvent.click(button);
    expect(onSelect).toHaveBeenCalledWith(suggestions[0]);
  });

  it("disables the proposals when the conversation cannot take a message", () => {
    const onSelect = vi.fn();
    render(
      <FollowUpSuggestions suggestions={suggestions} onSelect={onSelect} onDismiss={() => undefined} disabled />,
    );

    const button = screen.getByRole("button", { name: "Summarize the result and propose next steps." });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("says what clicking a proposal does", () => {
    render(
      <FollowUpSuggestions suggestions={suggestions} onSelect={() => undefined} onDismiss={() => undefined} />,
    );

    expect(screen.getByText("Click one to put it in the message box. Nothing is sent until you press Send.")).toBeInTheDocument();
  });

  it("dismisses a proposal without selecting it", () => {
    const onSelect = vi.fn();
    const onDismiss = vi.fn();
    render(
      <FollowUpSuggestions
        suggestions={suggestions}
        onSelect={onSelect}
        onDismiss={onDismiss}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Dismiss suggestion" }));
    expect(onDismiss).toHaveBeenCalledWith("continue");
    expect(onSelect).not.toHaveBeenCalled();
  });
});
