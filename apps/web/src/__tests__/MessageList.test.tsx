import { fireEvent, render, screen } from "@testing-library/react";

import { MessageList } from "../components/MessageList";

describe("MessageList", () => {
  it("exposes a semantic conversation hierarchy for messages", () => {
    render(
      <MessageList
        entries={[
          { kind: "user", text: "hello" },
          { kind: "assistant", text: "hi" },
        ]}
      />,
    );

    expect(screen.getByRole("log", { name: "Conversation" }))
      .toHaveAttribute("aria-live", "polite");
    expect(screen.getByRole("log", { name: "Conversation" }))
      .toHaveAttribute("aria-atomic", "false");
    expect(screen.getByRole("log", { name: "Conversation" }))
      .toHaveAttribute("aria-relevant", "additions");
    const you = screen.getByRole("article", { name: "You message" });
    expect(you).toHaveAttribute("data-kind", "user");
    expect(you.querySelector(".message-role")).toBeNull();
    const loopplane = screen.getByRole("article", { name: "LoopPlane message" });
    expect(loopplane).toHaveAttribute("data-kind", "assistant");
    expect(loopplane.querySelector(".message-role")).toBeNull();
    expect(screen.queryByText("You")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("renders entries in stream order: user, assistant markdown, tool, terminated", () => {
    render(
      <MessageList
        entries={[
          { kind: "user", text: "hello" },
          { kind: "assistant", text: "**hi**" },
          { kind: "tool", callId: "c1", name: "echo", outcome: "success" },
          { kind: "terminated", reason: "natural-completion", turns: 1 },
        ]}
      />,
    );
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(screen.getByText("hi").tagName).toBe("STRONG"); // assistant rendered as markdown
    expect(screen.queryByText("echo")).toBeNull(); // tool calls are the activity column's
    expect(screen.getByText("used 1 tool")).toBeInTheDocument();
    // the run's ending is written once, in the activity column, never in the transcript
    expect(screen.queryByText("completed")).toBeNull();
    expect(screen.queryByText(/natural-completion/)).toBeNull();
  });

  it("offers jump-to-latest only when scrolled up", () => {
    render(<MessageList entries={[{ kind: "assistant", text: "hi" }]} />);
    const region = screen.getByTestId("messages");
    expect(screen.queryByText("Jump to latest")).not.toBeInTheDocument();

    // Simulate a scrolled-up viewport (jsdom does not lay out scrolling).
    Object.defineProperty(region, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(region, "clientHeight", { value: 300, configurable: true });
    Object.defineProperty(region, "scrollTop", { value: 0, writable: true, configurable: true });
    fireEvent.scroll(region);

    expect(screen.getByText("Jump to latest")).toBeInTheDocument();
  });

  it("copies a message's text via the copy action", () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
      writable: true,
    });
    render(<MessageList entries={[{ kind: "user", text: "hello world" }]} />);
    fireEvent.click(screen.getByText("Copy"));
    expect(writeText).toHaveBeenCalledWith("hello world");
  });

  it("offers Regenerate on the latest assistant message and invokes the handler", () => {
    const onRegenerate = vi.fn();
    render(
      <MessageList
        entries={[
          { kind: "user", text: "go" },
          { kind: "assistant", text: "answer" },
        ]}
        onRegenerate={onRegenerate}
        canRegenerate
      />,
    );
    fireEvent.click(screen.getByText("Regenerate"));
    expect(onRegenerate).toHaveBeenCalled();
  });

  it("disables Regenerate while a run is in flight", () => {
    render(
      <MessageList
        entries={[{ kind: "assistant", text: "answer" }]}
        onRegenerate={() => undefined}
        canRegenerate={false}
      />,
    );
    expect(screen.getByText("Regenerate")).toBeDisabled();
  });

  it("says what to do next on an empty conversation, with no example prompts", () => {
    render(<MessageList entries={[]} />);
    expect(screen.getByRole("heading", { level: 2, name: "Start a conversation" }))
      .toBeInTheDocument();
    expect(screen.getByText("Ask a question, or tell me what you want done.")).toBeInTheDocument();
    expect(screen.queryByText("Explain what this project does")).toBeNull();
  });

  it("shows a loading skeleton for an empty conversation while loading", () => {
    render(<MessageList entries={[]} loading />);
    expect(screen.getByTestId("skeleton")).toBeInTheDocument();
  });
});
