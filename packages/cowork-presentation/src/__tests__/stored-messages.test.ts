import { describe, expect, it } from "vitest";

import { entryState, type ToolRecord } from "../activity";
import { initialState, lastRunOpen, reduce, userPrompt, type ChatState, type ConversationEntry } from "../state/chat";
import { chatFromMessages, wasAlreadyRead, type StoredItem } from "../state/storedMessages";

type Block = Extract<StoredItem, { role: string }>["blocks"][number];

const AT = Date.parse("2026-12-17T06:32:00Z");
const when = (minute: number) => new Date(AT + minute * 60_000).toISOString();
const text = (value: string): Block => ({ kind: "text", text: value });
const call = (id: string, tool_name = "grep"): Block => ({ kind: "tool-call", call_id: id, tool_name, input: { pattern: "x" } });
const result = (id: string, value = "a.py:1: x"): Block => ({
  kind: "tool-result",
  call_id: id,
  outcome: "success",
  outputs: [{ kind: "text", text: value }],
});

/** The items in order, one minute apart. */
function read(parts: Array<["user" | "assistant" | "tool", ...Block[]] | string>, server: { open?: boolean; running?: boolean } = {}): ChatState {
  const items = parts.map((part, index): StoredItem => {
    const place = { position: index + 2, recorded_at: when(index) };
    if (typeof part === "string") return { ...place, ended: part, turns_taken: 1 };
    const [role, ...blocks] = part;
    return { ...place, role, blocks };
  });
  return chatFromMessages({ open: false, running: false, ...server, items });
}

const tools = (chat: ChatState) => chat.entries.filter((entry): entry is ToolRecord => entry.kind === "tool");
const endings = (chat: ChatState) => chat.entries.filter((entry) => entry.kind === "past-ending");

describe("a stored conversation as the entries a live one draws", () => {
  it("keeps the words, the time of each message and what each tool was given and returned", () => {
    const chat = read([
      ["user", text("find it"), text("in the log")],
      ["assistant", text("Looking."), call("c1")],
      ["tool", { ...result("c1"), artifact_reference: "ref-1" } as Block],
      ["assistant", text("Found it.")],
      "natural-completion",
    ]);

    expect(chat.entries).toEqual([
      { kind: "user", text: "find it\n\nin the log", at: AT, over: true, position: 2 },
      { kind: "assistant", text: "Looking.", position: 3 },
      { kind: "tool", callId: "c1", name: "grep", input: { pattern: "x" }, outcome: "success", result: "a.py:1: x", artifactReference: "ref-1" },
      { kind: "assistant", text: "Found it.", position: 5 },
    ]);
    expect(chat.status).toBe("idle");
  });

  it("names what was attached: a file by its name, a picture by its format, the rest as a file", () => {
    const chat = read([
      ["user", { kind: "image", format: "image/png" }, { kind: "document", format: "application/pdf", name: "plan.pdf" }, { kind: "document", format: "application/pdf" }, { kind: "attached-file" }, text("see these")],
      "natural-completion",
    ]);

    expect(chat.entries[0]).toMatchObject({
      text: "see these",
      files: [{ kind: "picture", format: "image/png" }, "plan.pdf", { kind: "file" }, { kind: "file" }],
    });
  });

  it("gives a failed call its reason, and one the folder's scope refused as that", () => {
    const failed = (id: string, category: string, reason: string): Block => ({ kind: "tool-result", call_id: id, outcome: "failure", outputs: [], error: { category, reason } });
    const [broken, refused] = tools(
      read([
        ["user", text("go")],
        ["assistant", call("c1"), call("c2")],
        ["tool", failed("c1", "execution", "exit 1")],
        ["tool", failed("c2", "validation", "path resolves outside the working scope")],
        "natural-completion",
      ]),
    );

    expect(broken).toMatchObject({ outcome: "failure", result: "exit 1" });
    expect(broken).not.toHaveProperty("outOfScope");
    expect(refused).toMatchObject({ outcome: "failure", outOfScope: true });
  });

  it("gives a result to the latest call that waits for one when an id comes back in a later run", () => {
    const calls = tools(
      read([
        ["user", text("one")],
        ["assistant", call("c1")],
        "cancelled",
        ["user", text("two")],
        ["assistant", call("c1")],
        ["tool", result("c1", "second")],
        "natural-completion",
      ]),
    );

    expect(calls.map((each) => each.result)).toEqual([undefined, "second"]);
  });

  it("loses no text to a result without its call or to a reply before the first message", () => {
    const chat = read([["assistant", text("Before.")], ["tool", result("gone", "orphan output")], "cancelled", ["user", text("go")], "natural-completion"]);

    expect(chat.entries.slice(0, 2)).toEqual([
      { kind: "assistant", text: "Before.", position: 2 },
      { kind: "tool", callId: "gone", name: "gone", outcome: "success", result: "orphan output" },
    ]);
    expect(chat.entries.at(-1)).toMatchObject({ kind: "user", text: "go" });
  });

  it("is empty for a conversation in which nothing was said", () => {
    expect(chatFromMessages({ open: false, running: false, items: [] })).toEqual(initialState);
  });
});

describe("how a stored run ended", () => {
  it.each([
    ["cancelled", "stopped"],
    ["unrecoverable-error", "failed"],
    ["a-reason-this-client-does-not-know", "failed"],
    ["turn-budget-exhausted", "limited"],
    ["budget-exceeded", "limited"],
  ])("says %s as %s, and whether there is a reply above it", (reason, ending) => {
    expect(endings(read([["user", text("go")], ["assistant", text("Part")], reason]))).toEqual([{ kind: "past-ending", ending, replied: true }]);
    expect(endings(read([["user", text("go")], ["assistant", call("c1")], reason]))).toEqual([{ kind: "past-ending", ending, replied: false }]);
  });

  it("says nothing about a run that ended well", () => {
    const chat = read([["user", text("go")], ["assistant", text("Done")], "natural-completion"]);
    expect(endings(chat)).toEqual([]);
    expect(lastRunOpen(chat)).toBe(false);
    expect(lastRunOpen(userPrompt(chat, "next"))).toBe(true);
  });

  it("says nothing about an ending of a run that never had a message", () => {
    expect(endings(read([["user", text("one")], ["assistant", text("Done")], "natural-completion", "cancelled"]))).toEqual([]);
  });

  it("calls a run without an ending cut off, before the next message and at the end", () => {
    const chat = read([["user", text("one")], ["user", text("two")], ["assistant", text("Part")]]);

    expect(chat.entries.map((entry) => entry.kind)).toEqual(["user", "past-ending", "user", "assistant", "past-ending"]);
    expect(endings(chat)).toEqual([
      { kind: "past-ending", ending: "cut-off", replied: false },
      { kind: "past-ending", ending: "cut-off", replied: true },
    ]);
    expect(chat.status).toBe("idle");
  });

  it("leaves only the last run under way while the server says that one is", () => {
    const chat = read([["user", text("one")], ["assistant", call("c1")], ["user", text("two")], ["assistant", call("c2")]], { open: true, running: true });

    expect(chat.status).toBe("running");
    expect(endings(chat)).toHaveLength(1);
    expect(tools(chat).map((each) => entryState(each, chat))).toEqual(["interrupted", "running"]);
  });

  it("calls the last run cut off when the conversation is open but nothing runs in it", () => {
    const chat = read([["user", text("one")], ["assistant", text("Part")]], { open: true });

    expect(chat.status).toBe("idle");
    expect(endings(chat)).toEqual([{ kind: "past-ending", ending: "cut-off", replied: true }]);
  });

  it("says the last run is not over when it still goes in a conversation that takes no message", () => {
    const chat = read([["user", text("one")], ["user", text("two")], ["assistant", call("c1")]], { running: true });

    expect(chat.status).toBe("idle");
    expect(endings(chat).map((each) => each.kind === "past-ending" && each.ending)).toEqual(["cut-off", "not-over"]);
  });

  it("does not call a conversation running when its last run has ended", () => {
    const chat = read([["user", text("one")], "natural-completion"], { open: true, running: true });

    expect(chat.status).toBe("idle");
    expect(endings(chat)).toEqual([]);
  });

  it("passes over items, blocks and outputs it does not know, and keeps the rest", () => {
    const strange = { kind: "hologram", data: 1 } as unknown as Block;
    const known = read([["user", text("one")], ["assistant", text("Yes."), call("c1")], ["tool", result("c1", "ok")], "natural-completion"]);
    const items = [
      { position: 1, recorded_at: when(0), note: "new kind of item" },
      { position: 2, recorded_at: when(0), role: "user", blocks: [strange, text("one")] },
      { position: 2, recorded_at: when(1), role: "narrator", blocks: [text("Meanwhile")] },
      { position: 3, recorded_at: when(1), role: "assistant", blocks: [text("Yes."), strange, call("c1")] },
      { position: 4, recorded_at: when(2), role: "tool", blocks: [{ ...result("c1", "ok"), outputs: [strange, { kind: "text", text: "ok" }] }] },
      { position: 5, recorded_at: when(3), ended: "natural-completion", turns_taken: 1 },
      { position: 6, recorded_at: when(4) },
    ] as unknown as StoredItem[];

    expect(chatFromMessages({ open: false, running: false, items })).toEqual(known);
  });
});

describe("a message sent after what was read", () => {
  const last = (chat: ChatState): ConversationEntry | undefined => chat.entries.at(-1);

  it("has a time when the ones before it have one", () => {
    expect(last(userPrompt(read([["user", text("one")], "natural-completion"]), "two", 5_000))).toEqual({ kind: "user", text: "two", at: 5_000 });
  });

  it("has none in a conversation that was live from its start", () => {
    expect(last(userPrompt(userPrompt(initialState, "one", 1), "two", 2))).toEqual({ kind: "user", text: "two" });
  });
});

describe("frames of the stream that what was read already holds", () => {
  const running = read([["user", text("go")], ["assistant", text("Looking."), call("c1"), call("c2")], ["tool", result("c1")]], { open: true, running: true });
  const until = Date.parse(when(2));
  const event = (type: string, payload: unknown, minute: number) => ({ type, payload, occurred_at: when(minute) });
  const drop = (frame: ReturnType<typeof event>, chat = running) => wasAlreadyRead(chat, frame, until);

  it("drops words, reasoning and tool starts up to the last record, and keeps later ones", () => {
    for (const [type, payload] of [
      ["assistant-output-increment", { text: "Looking." }],
      ["assistant-reasoning-increment", { text: "hm" }],
      ["tool-call-started", { call_id: "c9", tool_name: "grep" }],
    ] as const) {
      expect(drop(event(type, payload, 1))).toBe(true);
      expect(drop(event(type, payload, 2))).toBe(true);
      expect(drop(event(type, payload, 3))).toBe(false);
    }
  });

  it("drops a later start of a call that was read and still runs, but not a new call", () => {
    expect(drop(event("tool-call-started", { call_id: "c2", tool_name: "grep" }, 3))).toBe(true);
    expect(drop(event("tool-call-started", { call_id: "c3", tool_name: "grep" }, 3))).toBe(false);
  });

  it("lets the result of a running call, usage and a warning through", () => {
    const done = event("tool-call-completed", { call_id: "c2", outcome: "success", outputs: [{ kind: "text", text: "ok" }] }, 3);
    expect(drop(done)).toBe(false);
    expect(tools(reduce(running, done)).at(-1)).toMatchObject({ outcome: "success", result: "ok" });
    expect(drop(event("turn-completed", { usage: {} }, 1))).toBe(false);
    expect(drop(event("diagnostic", { severity: "warning", category: "budget", message: "x" }, 1))).toBe(false);
  });

  it("keeps an approval or a question that still waits, and drops one that is over", () => {
    const approval = (id: string, minute: number) => event("approval-requested", { request_id: "r", tool_name: "grep", call_id: id }, minute);
    const question = event("question-asked", { request_id: "q", questions: [{ text: "Which?", options: [] }] }, 2);
    expect(drop(approval("c2", 1))).toBe(false);
    expect(drop(approval("c2", 3))).toBe(false);
    expect(drop(question)).toBe(false);
    // Its call has a result, or its run is over: nobody waits for an answer any more.
    expect(drop(approval("c1", 1))).toBe(true);
    const over = read([["user", text("go")], ["assistant", call("c1")], "cancelled"], { open: true });
    expect(drop(approval("c1", 1), over)).toBe(true);
    expect(drop(question, over)).toBe(true);
  });

  it("tells a repeated call by the run that is open, whatever the connection's status", () => {
    const again = event("tool-call-started", { call_id: "c2", tool_name: "grep" }, 3);
    expect(drop(again, { ...running, status: "error" })).toBe(true);
    expect(drop(again, { ...running, status: "idle" })).toBe(true);
    expect(drop(event("approval-requested", { request_id: "r", tool_name: "grep", call_id: "c2" }, 1), { ...running, status: "error" })).toBe(false);
  });

  it("takes an id that an earlier run left open for a new call in a later one", () => {
    const later = read([["user", text("one")], ["assistant", call("c1")], ["user", text("two")]], { open: true, running: true });
    expect(wasAlreadyRead(later, event("tool-call-started", { call_id: "c1", tool_name: "grep" }, 5), Date.parse(when(2)))).toBe(false);
  });

  it("keeps the end of the run that is open, also in the same millisecond as the last record", () => {
    const end = (minute: number) => event("run-terminated", { reason: "natural-completion", turns_taken: 1 }, minute);
    expect(drop(end(2))).toBe(false);
    expect(drop(end(-1))).toBe(true);
    expect(drop(end(2), read([["user", text("go")], ["assistant", text("Done")], "natural-completion"], { open: true }))).toBe(true);
  });

  it("drops all that is left of an earlier run, and of a last run that is over", () => {
    const second = read([["user", text("one")], ["assistant", text("Done")], "natural-completion", ["user", text("two")]], { open: true, running: true });
    const over = read([["user", text("one")], ["assistant", text("Done")], "natural-completion"], { open: true });
    for (const frame of [
      event("turn-completed", { usage: {} }, 1),
      event("diagnostic", { severity: "warning", category: "budget", message: "x" }, 1),
      event("tool-call-completed", { call_id: "c1", outcome: "success" }, 1),
    ]) {
      expect(wasAlreadyRead(second, frame, Date.parse(when(3)))).toBe(true);
      expect(wasAlreadyRead(over, frame, Date.parse(when(2)))).toBe(true);
    }
    expect(wasAlreadyRead(second, event("turn-completed", { usage: {} }, 3), Date.parse(when(3)))).toBe(false);
  });

  it("drops the end of an earlier run after a message was sent here, though that has an earlier time", () => {
    const over = read([["user", text("one")], ["assistant", text("Done")], "natural-completion"], { open: true });
    const sent = userPrompt(over, "two", Date.parse(when(-10)));
    const end = (minute: number) => event("run-terminated", { reason: "natural-completion", turns_taken: 1 }, minute);
    expect(wasAlreadyRead(sent, end(2), Date.parse(when(2)), true)).toBe(true);
    expect(wasAlreadyRead(sent, end(3), Date.parse(when(2)), true)).toBe(false);
  });

  it("keeps a frame without a time", () => {
    expect(wasAlreadyRead(running, { type: "assistant-output-increment", payload: { text: "x" } }, until)).toBe(false);
  });
});
