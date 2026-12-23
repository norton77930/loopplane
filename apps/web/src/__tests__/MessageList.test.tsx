import { fireEvent, render, screen, within } from "@testing-library/react";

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
    Object.defineProperty(region, "scrollTop", { value: 700, writable: true, configurable: true });
    fireEvent.scroll(region);
    region.scrollTop = 0;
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

/** The reply so far; `more` adds text that makes the transcript 300 px taller. */
const reply = (more = false) => [{ kind: "assistant" as const, text: more ? "hi, and then more" : "hi" }];

/**
 * A 300 px view over a transcript, as a browser keeps it (jsdom has no layout): the position
 * never passes the end, so content that gets shorter pulls it up.
 */
function scrollingView() {
  const view = render(<MessageList entries={reply()} />);
  const region = screen.getByTestId("messages");
  let height = 1000;
  let top = 0;
  const total = () => height + (region.textContent?.includes("more") ? 300 : 0);
  const clamp = () => (top = Math.max(0, Math.min(top, total() - 300)));
  Object.defineProperty(region, "scrollHeight", { get: total, configurable: true });
  Object.defineProperty(region, "clientHeight", { value: 300, configurable: true });
  Object.defineProperty(region, "scrollTop", {
    get: clamp,
    set: (value: number) => {
      top = value;
      clamp();
    },
    configurable: true,
  });
  region.scrollTop = 700;
  fireEvent.scroll(region);
  return {
    region,
    resize(next: number) {
      height = next;
      clamp();
    },
    add: () => view.rerender(<MessageList entries={reply(true)} />),
    jump: () => screen.queryByRole("button", { name: "Jump to latest" }),
  };
}

describe("MessageList follows the newest line", () => {
  it("keeps following when text lands before the scroll event is handled", () => {
    const { region, resize, add, jump } = scrollingView();

    resize(1070);
    fireEvent.scroll(region);

    expect(jump()).toBeNull();
    add();
    expect(region.scrollTop).toBe(1070);
  });

  it("keeps following when the content gets shorter", () => {
    const { region, resize, add, jump } = scrollingView();

    resize(800);
    fireEvent.scroll(region);

    expect(jump()).toBeNull();
    add();
    expect(region.scrollTop).toBe(800);
  });

  it("keeps following when shorter content grows again before any scroll event", () => {
    const { region, resize, add, jump } = scrollingView();

    resize(800);
    add();

    expect(region.scrollTop).toBe(800);
    expect(jump()).toBeNull();
  });

  it("stays where the reader scrolled up to", () => {
    const { region, add, jump } = scrollingView();

    region.scrollTop = 200;
    fireEvent.scroll(region);
    add();

    expect(region.scrollTop).toBe(200);
    expect(jump()).not.toBeNull();
  });

  it("takes a small step up as the reader's too", () => {
    // Touch and a trackpad move a few pixels at a time: taken back each time, they never get away.
    const { region, add, jump } = scrollingView();

    region.scrollTop = 680;
    fireEvent.scroll(region);
    add();

    expect(region.scrollTop).toBe(680);
    expect(jump()).not.toBeNull();
  });

  it("does not take the reader back when text lands before their scroll event", () => {
    const { region, add, jump } = scrollingView();

    region.scrollTop = 200;
    add();

    expect(region.scrollTop).toBe(200);
    expect(jump()).not.toBeNull();
  });

  it("follows what was held back of a reply once it is drawn at the end", () => {
    const entries = [{ kind: "assistant" as const, text: "| a |\n|---|\n| more" }];
    const { rerender } = render(<MessageList entries={entries} streaming />);
    const region = screen.getByTestId("messages");
    Object.defineProperty(region, "scrollHeight", { get: () => (region.textContent?.includes("more") ? 1300 : 1000), configurable: true });
    Object.defineProperty(region, "clientHeight", { value: 300, configurable: true });
    Object.defineProperty(region, "scrollTop", { value: 700, writable: true, configurable: true });
    fireEvent.scroll(region);

    rerender(<MessageList entries={entries} />);

    expect(region.scrollTop).toBe(1300);
  });

  it("follows again once the reader is back within 40 px of the end", () => {
    const { region, add, jump } = scrollingView();

    region.scrollTop = 200;
    fireEvent.scroll(region);
    region.scrollTop = 659;
    fireEvent.scroll(region);
    expect(jump()).not.toBeNull();
    region.scrollTop = 660;
    fireEvent.scroll(region);

    expect(jump()).toBeNull();
    add();
    expect(region.scrollTop).toBe(1000);
  });
});

describe("MessageList files on a sent message", () => {
  const sent = { kind: "user" as const, text: "look at these", files: ["b.png", "a-very-long-report-name.pdf"] };
  afterEach(() => localStorage.clear());

  it("names them under the text, inside the bubble, in the order given", () => {
    render(<MessageList entries={[sent]} />);
    const list = screen.getByRole("list", { name: "Attached files" });
    const items = within(list).getAllByRole("listitem");

    expect(items.map((item) => item.textContent)).toEqual(sent.files);
    for (const item of items) expect(item.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    const bubble = document.querySelector(".bubble") as HTMLElement;
    expect(bubble.firstChild?.textContent).toBe("look at these");
    expect(bubble.lastElementChild).toBe(list);
  });

  it("draws no list where no file went", () => {
    render(<MessageList entries={[{ kind: "user", text: "just words" }]} />);
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("names the list in Traditional Chinese", () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(<MessageList entries={[sent]} />);
    expect(screen.getByRole("list", { name: "附加的檔案" })).toBeInTheDocument();
  });
});
