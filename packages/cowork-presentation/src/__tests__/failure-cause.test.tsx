import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { PresentationI18nProvider } from "../i18n/i18n";
import { failureCauseOf } from "../failureCause";
import { initialState, reduce, type ChatState } from "../state/chat";
import { chatFromMessages, type StoredItem } from "../state/storedMessages";

const HOST_WORDS = "HOST-WORDS-41";

interface Failure {
  tool?: string;
  category: string;
  reason: string;
  deniedBy?: string;
}

function live({ tool = "read_file", category, reason, deniedBy }: Failure): ChatState {
  const events = [
    { type: "tool-call-started", payload: { call_id: "c1", tool_name: tool, input: {} } },
    {
      type: "tool-call-completed",
      payload: { call_id: "c1", outcome: "failure", error: { category, reason }, ...(deniedBy ? { denied_by: deniedBy } : {}) },
    },
  ];
  return events.reduce((chat, event) => reduce(chat, event), initialState);
}

function stored({ tool = "read_file", category, reason }: Failure): ChatState {
  const items: StoredItem[] = [
    {
      position: 1,
      recorded_at: "2026-01-01T00:00:00Z",
      role: "assistant",
      blocks: [{ kind: "tool-call", call_id: "c1", tool_name: tool, input: {} }],
    },
    {
      position: 2,
      recorded_at: "2026-01-01T00:00:01Z",
      role: "tool",
      blocks: [{ kind: "tool-result", call_id: "c1", outcome: "failure", outputs: [], error: { category, reason } }],
    },
  ];
  return chatFromMessages({ open: true, running: true, items });
}

/** What the collapsed row says. */
function word(chat: ChatState, locale: "en" | "zh-TW" = "en"): string | null {
  const { container, unmount } = render(
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      <ActivityColumn chat={chat} />
    </PresentationI18nProvider>,
  );
  const status = container.querySelector(".tool-status")!;
  expect(status).toHaveAttribute("data-state", "failure");
  const text = status.textContent;
  unmount();
  return text;
}

const denial = (reason: string, deniedBy?: string): Failure => ({ category: "policy-denial", reason, ...(deniedBy ? { deniedBy } : {}) });

describe("why a collapsed tool row failed (issue #42)", () => {
  it.each<[string, Failure, string, string]>([
    ["a rule", denial("read_file is denied by a permission rule", "policy"), "Blocked by a permission rule", "被權限規則擋下"],
    ["a rule, tool name quoted", denial("tool 'read_file' denied by permission rule", "policy"), "Blocked by a permission rule", "被權限規則擋下"],
    ["a hook", denial(HOST_WORDS, "hook"), "Blocked by a hook", "被 hook 擋下"],
    ["a hook that writes like a rule", denial("read_file is denied by a permission rule", "hook"), "Blocked by a hook", "被 hook 擋下"],
    ["another policy", denial(HOST_WORDS, "policy"), "Blocked by a policy of this app", "被應用程式的政策擋下"],
    ["plan mode", denial("plan mode is active: 'write_file' is not a read-only tool", "policy"), "Plan mode allows only reading", "規劃模式只能讀取"],
    ["the network setting", denial("network egress is disabled: tool 'web_fetch' requires network access", "policy"), "Network access is off", "網路連線已關閉"],
    ["no folder", denial("This tool needs a workspace folder bound to the conversation."), "No folder is bound", "還沒有綁定資料夾"],
    ["the depth cap", denial("subagent depth cap reached (1); refusing to spawn a subagent"), "Limit for this tool reached", "已達這個工具的上限"],
    ["the message cap", denial("message cap reached; message not sent"), "Limit for this tool reached", "已達這個工具的上限"],
    [
      "nobody to ask after the approval model",
      denial("not allowed: the approval model failed, and nobody is there to approve this call"),
      "Nobody was there to allow it",
      "沒有人可以核准",
    ],
    ["an exit code", { tool: "run_command", category: "execution", reason: "command failed with exit code 3: secret" }, "Exit code 3", "結束代碼 3"],
    ["a time limit", { category: "timeout", reason: "read_file exceeded its 60.0s execution time limit" }, "Stopped: took too long", "超過時間限制，已停止"],
  ])("names %s", (_name, failure, en, zh) => {
    expect(word(live(failure))).toBe(en);
    expect(word(live(failure), "zh-TW")).toBe(zh);
  });

  it("stays neutral for a denial recorded without what refused it, and shows none of its words", () => {
    for (const chat of [live(denial(HOST_WORDS)), stored(denial(HOST_WORDS)), live(denial(HOST_WORDS, "something-new"))]) {
      expect(word(chat)).toBe("Not allowed");
      expect(word(chat, "zh-TW")).toBe("不允許執行");
    }
  });

  it("does not say that nobody was there when a stop ended the wait for an answer", () => {
    // The runtime writes this sentence for a reviewer who left and for Stop.
    for (const chat of [live(denial("reviewer disconnected")), stored(denial("reviewer disconnected"))]) {
      expect(word(chat)).toBe("Ended before it was answered");
      expect(word(chat, "zh-TW")).toBe("沒有得到回答就結束了");
    }
  });

  it("names a rule and an exit code in a conversation read from its records too", () => {
    expect(word(stored(denial("read_file is denied by a permission rule")))).toBe("Blocked by a permission rule");
    expect(word(stored({ tool: "run_command", category: "execution", reason: "command failed with exit code -1: x" }))).toBe("Exit code -1");
  });

  it("reads an exit code only from the command tool", () => {
    expect(word(live({ tool: "other", category: "execution", reason: "command failed with exit code 3: x" }))).toBe(
      "command failed with exit code 3: x",
    );
  });

  it("does not give another tool's own text the runtime's phrase", () => {
    // An MCP server's error text arrives as an execution error.
    for (const reason of [
      "path resolves outside the working scope",
      "stale write rejected: a",
      "the tool arguments arrived incomplete",
    ]) {
      expect(word(live({ tool: "mcp_tool", category: "execution", reason }))).toBe(reason);
    }
    const missing = { outcome: "failure", error: { category: "execution", reason: "cannot read a: no such file or directory" } } as const;
    expect(failureCauseOf(missing, "mcp_tool")).toBeUndefined();
    expect(failureCauseOf(missing, "read_file")).toBe("fileNotFound");
  });

  it("keeps the first line of an error it has no words for, before a general word", () => {
    expect(word(live({ category: "validation", reason: "old_string not found in a.txt\nmore" }))).toBe("old_string not found in a.txt");
    expect(word(live({ category: "execution", reason: "not a directory: a" }))).toBe("not a directory: a");
  });
});
