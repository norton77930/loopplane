import { readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { MessageList } from "../components/MessageList";
import { ShellFrame } from "../components/ShellFrame";
import { REDESIGN_FIXTURES } from "../__fixtures__/redesign";
import { initialState, type ConversationEntry } from "../state/chat";

const styles = readFileSync("src/styles.css", "utf8");

const tool = (callId: string, name = "grep"): ConversationEntry => ({ kind: "tool", callId, name, outcome: "success", input: { pattern: "x" }, result: "a.py:1: x" });

describe("the transcript as prose", () => {
  it("leaves tool calls and their output out of it, with one line saying how many", () => {
    render(
      <MessageList
        entries={[
          { kind: "user", text: "find it" },
          tool("c1"),
          tool("c2", "read_file"),
          { kind: "assistant", text: "Found it." },
          tool("c3"),
        ]}
      />,
    );

    expect(screen.queryByTestId("tool-card")).toBeNull();
    expect(screen.queryByText("a.py:1: x")).toBeNull();
    expect(screen.getByText("used 2 tools")).toBeInTheDocument();
    expect(screen.getByText("used 1 tool")).toBeInTheDocument();
    expect(screen.getByLabelText("You message")).toHaveTextContent("find it");
    expect(screen.getByLabelText("LoopPlane message")).toHaveTextContent("Found it.");
  });

  it("opens the activity column from that line, even where it is folded away", () => {
    const entries = [{ kind: "user", text: "go" }, tool("c1")] as ConversationEntry[];
    render(
      <ShellFrame
        rail={<nav />}
        conversationPanel={null}
        conversationPanelOpen={false}
        activity={<ActivityColumn chat={{ ...initialState, entries }} />}
      >
        <MessageList entries={entries} />
      </ShellFrame>,
    );
    const shell = document.querySelector(".shell")!;
    expect(shell).toHaveAttribute("data-activity-open", "false");

    fireEvent.click(screen.getByRole("button", { name: /used 1 tool/ }));

    expect(shell).toHaveAttribute("data-activity-open", "true");
  });
});

describe("a reply still being written", () => {
  const entries = [{ kind: "user", text: "go" }, { kind: "assistant", text: "The failure is a **PermissionError**" }] as ConversationEntry[];

  it("marks the last reply as streaming so a caret follows its text", () => {
    render(<MessageList entries={entries} streaming />);

    expect(screen.getByLabelText("LoopPlane message")).toHaveAttribute("data-streaming", "true");
  });

  it("draws no caret on a reply that is finished, or while the person's own message is the last entry", () => {
    const { unmount } = render(<MessageList entries={entries} />);
    expect(screen.getByLabelText("LoopPlane message")).not.toHaveAttribute("data-streaming");
    unmount();
    render(<MessageList entries={[entries[1]!, entries[0]!]} streaming />);
    expect(screen.getByLabelText("LoopPlane message")).not.toHaveAttribute("data-streaming");
  });

  it("styles the caret as a static accent block that never blinks", () => {
    const rule = /\.message-assistant\[data-streaming="true"\] \.markdown > :last-child::after\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(rule).toMatch(/background:\s*var\(--accent\)/);
    expect(rule).not.toMatch(/animation/);
  });
});

describe("an approval that waits", () => {
  const entries = [
    { kind: "user", text: "go" },
    tool("c1"),
    { kind: "assistant", text: "I will change it." },
    { kind: "tool", callId: "c2", name: "edit_file", input: { path: "a.py" } },
  ] as ConversationEntry[];

  it("leaves a line after the tool line saying so, where the call it is about sits, not another count", () => {
    render(<MessageList entries={entries} waitingCall="c2" />);

    expect(screen.getAllByText(/^used \d tools?$/)).toHaveLength(1);
    expect(screen.getByText("used 1 tool")).toBeInTheDocument();
    expect(screen.getByText("Waiting for your approval")).toBeInTheDocument();
  });

  it("counts the other calls of the same run beside it", () => {
    render(<MessageList entries={[...entries, tool("c3")]} waitingCall="c2" />);

    // One line for the call before the reply, one for the call beside the waiting one.
    expect(screen.getAllByText("used 1 tool", { selector: ".used-tools:not([data-waiting])" })).toHaveLength(2);
    expect(screen.getAllByText("Waiting for your approval")).toHaveLength(1);
  });

  it("opens the activity column, where the approval is docked", () => {
    render(
      <ShellFrame
        rail={<nav />}
        conversationPanel={null}
        conversationPanelOpen={false}
        activity={<ActivityColumn chat={{ ...initialState, entries }} />}
      >
        <MessageList entries={entries} waitingCall="c2" />
      </ShellFrame>,
    );
    const shell = document.querySelector(".shell")!;
    expect(shell).toHaveAttribute("data-activity-open", "false");

    fireEvent.click(screen.getByRole("button", { name: /Waiting for your approval/ }));

    expect(shell).toHaveAttribute("data-activity-open", "true");
  });

  it("is drawn in the warning colour so it is told from the tool line by more than its words", () => {
    const rule = /\.used-tools\[data-waiting\]\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(rule).toMatch(/--warn/);
  });
});

describe("a transcript that is resized", () => {
  it("stays at its newest line when the room under it shrinks, as when the activity column opens", () => {
    const observers: Array<() => void> = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: () => void) {
          observers.push(callback);
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      render(<MessageList entries={[{ kind: "user", text: "go" }, { kind: "assistant", text: "a reply" }]} />);
      const region = screen.getByTestId("messages");
      Object.defineProperty(region, "scrollHeight", { value: 800, configurable: true });
      Object.defineProperty(region, "clientHeight", { value: 150, configurable: true });
      Object.defineProperty(region, "scrollTop", { value: 0, writable: true, configurable: true });

      observers.forEach((callback) => callback());

      expect(region.scrollTop).toBe(800);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("stays where the person scrolled to when it is resized", () => {
    const observers: Array<() => void> = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: () => void) {
          observers.push(callback);
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      render(<MessageList entries={[{ kind: "user", text: "go" }, { kind: "assistant", text: "a reply" }]} />);
      const region = screen.getByTestId("messages");
      Object.defineProperty(region, "scrollHeight", { value: 800, configurable: true });
      Object.defineProperty(region, "clientHeight", { value: 150, configurable: true });
      Object.defineProperty(region, "scrollTop", { value: 650, writable: true, configurable: true });
      fireEvent.scroll(region);
      region.scrollTop = 100;
      fireEvent.scroll(region);

      observers.forEach((callback) => callback());

      expect(region.scrollTop).toBe(100);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("a transcript that is following", () => {
  it("switches the browser's scroll anchoring off, so only the reader and the following move it", () => {
    // Anchoring lowers the position when something above the view gets shorter, as a reader would.
    render(<MessageList entries={[{ kind: "assistant", text: "hi" }]} />);
    const region = screen.getByTestId("messages");
    Object.defineProperty(region, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(region, "clientHeight", { value: 300, configurable: true });
    Object.defineProperty(region, "scrollTop", { value: 700, writable: true, configurable: true });
    fireEvent.scroll(region);
    expect(region).toHaveAttribute("data-following", "true");

    region.scrollTop = 100;
    fireEvent.scroll(region);

    expect(region).not.toHaveAttribute("data-following");
    expect(styles).toMatch(/\.messages\[data-following="true"\]\s*\{[^}]*overflow-anchor:\s*none/);
  });
});

describe("a note at the end of the transcript (#180)", () => {
  const entries: ConversationEntry[] = [{ kind: "user", text: "go" }, { kind: "assistant", text: "a reply" }];

  it("comes after the last message, and comes into view when it appears", () => {
    const { rerender } = render(<MessageList entries={entries} />);
    const region = screen.getByTestId("messages");
    Object.defineProperty(region, "scrollHeight", { value: 800, configurable: true });
    Object.defineProperty(region, "clientHeight", { value: 150, configurable: true });
    Object.defineProperty(region, "scrollTop", { value: 0, writable: true, configurable: true });

    rerender(<MessageList entries={entries} endNote={<p>It stopped.</p>} />);

    expect(region.lastElementChild).toHaveTextContent("It stopped.");
    expect(region.scrollTop).toBe(800);
  });

  it("is said too where nothing of the conversation was kept", () => {
    render(<MessageList entries={[]} endNote={<p>It stopped.</p>} />);
    expect(screen.getByTestId("messages").lastElementChild).toHaveTextContent("It stopped.");
  });
});

describe("jump to latest", () => {
  function scrolledUp() {
    render(<MessageList entries={[{ kind: "assistant", text: "hi" }]} />);
    const region = screen.getByTestId("messages");
    Object.defineProperty(region, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(region, "clientHeight", { value: 300, configurable: true });
    Object.defineProperty(region, "scrollTop", { value: 700, writable: true, configurable: true });
    fireEvent.scroll(region);
    region.scrollTop = 0;
    fireEvent.scroll(region);
    return region;
  }

  it("sits in a strip of its own beside the transcript, never inside it", () => {
    const region = scrolledUp();

    const button = screen.getByRole("button", { name: "Jump to latest" });
    expect(region.contains(button)).toBe(false);
    expect(button.closest(".jump-strip")).not.toBeNull();
    expect(region.nextElementSibling).toBe(button.closest(".jump-strip"));
  });

  it("keeps its strip when there is nothing to jump to, so the transcript does not shift", () => {
    render(<MessageList entries={[{ kind: "assistant", text: "hi" }]} />);

    expect(document.querySelector(".jump-strip")).not.toBeNull();
    expect(screen.queryByRole("button", { name: "Jump to latest" })).toBeNull();
  });

  it("is laid out in the flow, not floated over the text", () => {
    const rule = (selector: string) => new RegExp(`${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(styles)?.[1] ?? "";

    for (const selector of [".jump-strip", ".jump-latest"]) {
      expect(rule(selector), selector).not.toBe("");
      expect(rule(selector), selector).not.toMatch(/position:\s*(sticky|absolute|fixed)/);
    }
    expect(rule(".jump-strip")).toMatch(/flex:\s*none/);
    expect(rule(".jump-strip")).toMatch(/height:\s*\d+px/);
  });
});

describe("long lines", () => {
  it("scrolls a code block inside itself and lets prose break an unbroken string", () => {
    const block = /\.markdown pre\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    const prose = /\.message\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    const messages = /\.messages\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(block).toMatch(/overflow-x:\s*auto/);
    expect(prose).toMatch(/min-width:\s*0/);
    expect(prose).toMatch(/overflow-wrap:\s*anywhere/);
    // The transcript never grows wider than the column, whatever a message holds.
    expect(messages).toMatch(/overflow-x:\s*hidden/);
  });
});

describe("copying", () => {
  it("says it copied, on a message and on a code block, and goes back after a moment", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true, writable: true });
    render(
      <MessageList
        entries={[
          { kind: "user", text: "hello" },
          { kind: "assistant", text: "```ts\nconst a = 1;\n```" },
        ]}
      />,
    );

    const copyCode = screen.getByRole("button", { name: "Copy code" });
    expect(copyCode).toHaveTextContent("Copy");
    fireEvent.click(copyCode);
    expect(await screen.findByText("Copied")).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining("const a = 1;"));
    expect(await screen.findAllByText("Copy", {}, { timeout: 3000 })).not.toHaveLength(0);
  });

  it("names the language of a code block above it, where the copy control is, never over the code", () => {
    render(<MessageList entries={[{ kind: "assistant", text: "```typescript\nlet a;\n```" }]} />);

    const head = document.querySelector(".code-head")!;
    expect(head).toHaveTextContent("typescript");
    expect(head.contains(screen.getByRole("button", { name: "Copy code" }))).toBe(true);
    expect(head.nextElementSibling?.tagName).toBe("PRE");
    const rule = /\.code-copy\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    expect(rule).not.toMatch(/position:\s*absolute/);
  });

  it("sets a code block's own line height, so it does not grow with the prose of the language it sits in", () => {
    const rule = /\.markdown pre\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(rule).toMatch(/line-height:\s*1\.[3-6]\d*\s*;/);
  });

  it("shows a cue on a code block that scrolls sideways, whatever the scrollbar", () => {
    const rule = /\.markdown pre\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(rule).toMatch(/scrollbar-width:\s*thin/);
    expect(rule).toMatch(/background-attachment:\s*local,\s*local,\s*scroll,\s*scroll/);
  });
});

describe("the captured reply text, which the plain renderer reads as CommonMark", () => {
  it.each(["en", "zh-TW"] as const)("renders no literal asterisk in the %s closing reply", (locale) => {
    const { container } = render(
      <MessageList entries={[{ kind: "assistant", text: REDESIGN_FIXTURES[locale].current.replyDone }]} />,
    );

    expect(container.querySelector(".markdown strong")).not.toBeNull();
    expect(container.textContent).not.toContain("*");
  });
});
