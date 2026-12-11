import { describe, expect, it } from "vitest";

import {
  CONVERSATION_NOTES_KEY,
  conversationGroupOf,
  formatConversationTime,
  groupConversations,
  readConversationNotes,
  writeConversationNotes,
} from "../conversations";
import { chatRunState, endedStateOf, isEndedState } from "../runState";
import { initialState, type ChatState } from "../state/chat";

const NOW = new Date(2026, 11, 11, 15, 30);
const at = (day: number, hour = 10, minute = 5) => new Date(2026, 11, day, hour, minute);

describe("conversation groups", () => {
  it("groups by the viewer's calendar day, not by the last 24 hours", () => {
    expect(conversationGroupOf(at(11, 0, 1), NOW)).toBe("today");
    expect(conversationGroupOf(at(10, 23, 59), NOW)).toBe("yesterday");
    expect(conversationGroupOf(at(9), NOW)).toBe("earlier");
  });

  it("puts an unknown or invalid time under Earlier", () => {
    expect(conversationGroupOf(null, NOW)).toBe("earlier");
    expect(conversationGroupOf(new Date("nope"), NOW)).toBe("earlier");
  });

  it("keeps order inside a group and leaves empty groups out", () => {
    const items = [
      { id: "a", at: at(4) },
      { id: "b", at: at(11) },
      { id: "c", at: null },
      { id: "d", at: at(11, 9) },
    ];
    const groups = groupConversations(items, NOW);
    expect(groups.map((group) => group.key)).toEqual(["today", "earlier"]);
    expect(groups[0]!.items.map((item) => item.id)).toEqual(["b", "d"]);
    expect(groups[1]!.items.map((item) => item.id)).toEqual(["a", "c"]);
  });
});

describe("conversation time", () => {
  it("shows the clock time for today and yesterday on 24 hours", () => {
    expect(formatConversationTime(at(11, 14, 20), "en", NOW)).toBe("14:20");
    expect(formatConversationTime(at(10, 0, 5), "en", NOW)).toBe("00:05");
    expect(formatConversationTime(at(11, 9, 41), "zh-TW", NOW)).toBe("09:41");
  });

  it("shows the date for an earlier day, in the language", () => {
    expect(formatConversationTime(at(6), "en", NOW)).toBe("Dec 6");
    expect(formatConversationTime(at(6), "zh-TW", NOW)).toMatch(/12月6日/);
  });

  it("shows nothing for an unknown time", () => {
    expect(formatConversationTime(null, "en", NOW)).toBe("");
  });
});

describe("what the device remembers about conversations", () => {
  it("round-trips through storage", () => {
    localStorage.clear();
    writeConversationNotes({ s1: { at: 5, state: "failed", folder: "loopplane" } });
    expect(readConversationNotes()).toEqual({ s1: { at: 5, state: "failed", folder: "loopplane" } });
  });

  it("drops anything that is not a note: wrong types, a state that is not an ending", () => {
    localStorage.setItem(
      CONVERSATION_NOTES_KEY,
      JSON.stringify({
        ok: { at: 1, state: "completed" },
        running: { state: "streaming" },
        bad: { at: "yesterday", folder: 7 },
        junk: 4,
      }),
    );
    expect(readConversationNotes()).toEqual({ ok: { at: 1, state: "completed" } });
  });

  it("reads an unreadable value as no notes", () => {
    localStorage.setItem(CONVERSATION_NOTES_KEY, "{not json");
    expect(readConversationNotes()).toEqual({});
    localStorage.setItem(CONVERSATION_NOTES_KEY, "[1,2]");
    expect(readConversationNotes()).toEqual({});
  });
});

describe("run state of a conversation", () => {
  const running = (over: Partial<ChatState> = {}): ChatState => ({ ...initialState, status: "running", ...over });

  it("names the endings from their reason", () => {
    expect(endedStateOf("natural-completion")).toBe("completed");
    expect(endedStateOf("cancelled")).toBe("stopped");
    expect(endedStateOf("anything", true)).toBe("stopped");
    expect(endedStateOf("turn-budget-exhausted")).toBe("limited");
    expect(endedStateOf("budget-exceeded")).toBe("limited");
    expect(endedStateOf("unrecoverable-error")).toBe("failed");
    expect(isEndedState("completed")).toBe(true);
    expect(isEndedState("streaming")).toBe(false);
  });

  it("reads idle, streaming, tool and approval from the chat", () => {
    expect(chatRunState(initialState)).toBe("idle");
    expect(chatRunState(running())).toBe("streaming");
    expect(
      chatRunState(running({ entries: [{ kind: "tool", callId: "c1", name: "grep", input: {} } as never] })),
    ).toBe("tool");
    expect(
      chatRunState(running({ pendingApproval: { requestId: "r1", toolName: "write_file" } as never })),
    ).toBe("approval");
  });

  it("reads an error as failed", () => {
    expect(chatRunState({ ...initialState, status: "error" })).toBe("failed");
  });
});
