import { readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { MessageList } from "../components/MessageList";
import { ShellFrame } from "../components/ShellFrame";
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

describe("jump to latest", () => {
  function scrolledUp() {
    render(<MessageList entries={[{ kind: "assistant", text: "hi" }]} />);
    const region = screen.getByTestId("messages");
    Object.defineProperty(region, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(region, "clientHeight", { value: 300, configurable: true });
    Object.defineProperty(region, "scrollTop", { value: 0, writable: true, configurable: true });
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

  it("shows a cue on a code block that scrolls sideways, whatever the scrollbar", () => {
    const rule = /\.markdown pre\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(rule).toMatch(/scrollbar-width:\s*thin/);
    expect(rule).toMatch(/background-attachment:\s*local,\s*local,\s*scroll,\s*scroll/);
  });
});
