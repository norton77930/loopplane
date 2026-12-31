import { describe, expect, it } from "vitest";

import {
  approvalDecided,
  initialState,
  questionAnswered,
  reduce,
  type ChatState,
  type RawEvent,
} from "../state/chat";

const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });

function run(events: RawEvent[], from: ChatState = initialState): ChatState {
  return events.reduce(reduce, from);
}

describe("tool rows keep what the events carry", () => {
  it("keeps the call input and the text of the result", () => {
    const state = run([
      ev("tool-call-started", { call_id: "c1", tool_name: "todo_write", input: { todos: [1, 2, 3] } }),
      ev("tool-call-completed", {
        call_id: "c1",
        outcome: "success",
        outputs: [
          { kind: "text", text: "Recorded 3 todos" },
          { kind: "image", media: "AAAA", format: "png" },
        ],
      }),
    ]);

    expect(state.entries[0]).toMatchObject({
      kind: "tool",
      input: { todos: [1, 2, 3] },
      result: "Recorded 3 todos",
      outcome: "success",
    });
  });

  it("falls back to the error reason when a failed call has no output", () => {
    const state = run([
      ev("tool-call-started", { call_id: "c1", tool_name: "read_file", input: {} }),
      ev("tool-call-completed", {
        call_id: "c1",
        outcome: "failure",
        outputs: [],
        error: { category: "execution", reason: "no such file" },
      }),
    ]);

    expect(state.entries[0]).toMatchObject({ outcome: "failure", result: "no such file" });
  });

  it("adds no empty fields to a bare tool entry", () => {
    const state = run([ev("tool-call-started", { call_id: "c1", tool_name: "echo" })]);

    expect(state.entries[0]).toEqual({ kind: "tool", callId: "c1", name: "echo" });
  });
});

describe("approval", () => {
  const asked = [
    ev("tool-call-started", { call_id: "c1", tool_name: "publish_note", input: { title: "t" } }),
    ev("approval-requested", {
      request_id: "r1",
      call_id: "c1",
      tool_name: "publish_note",
      input_summary: "title='t'",
    }),
  ];

  it("keeps the tool input summary on the pending approval", () => {
    expect(run(asked).pendingApproval).toEqual({
      requestId: "r1",
      toolName: "publish_note",
      askedAt: expect.any(Number),
      callId: "c1",
      inputSummary: { title: "t" },
    });
  });

  it("lists the full input the call started with when the runtime's summary was cut short", () => {
    const body = "word ".repeat(100);
    const input = { title: "t", body, tags: ["a"], overwrite: true };
    const state = run([
      ev("tool-call-started", { call_id: "c1", tool_name: "publish_note", input }),
      ev("approval-requested", {
        request_id: "r1",
        call_id: "c1",
        tool_name: "publish_note",
        input_summary: `title='t', body='${body}`.slice(0, 200),
      }),
    ]);

    expect(state.pendingApproval?.inputSummary).toEqual(input);
  });

  it("keeps the runtime's summary when the call started with no input", () => {
    const state = run([
      ev("tool-call-started", { call_id: "c1", tool_name: "publish_note" }),
      ev("approval-requested", { request_id: "r1", call_id: "c1", tool_name: "publish_note", input_summary: "a=1" }),
    ]);

    expect(state.pendingApproval?.inputSummary).toBe("a=1");
  });

  it("marks the call as denied by the user, apart from a tool failure", () => {
    const denied = approvalDecided(run(asked), { allow: false });
    const state = run(
      [ev("tool-call-completed", { call_id: "c1", outcome: "failure", error: { category: "policy-denial", reason: "denied by reviewer" } })],
      denied,
    );

    expect(state.pendingApproval).toBeUndefined();
    expect(state.entries[0]).toMatchObject({ outcome: "failure", denied: true });
  });

  it("still marks the call when the runtime's failure arrives before the decision is recorded", () => {
    const completedFirst = run(
      [ev("tool-call-completed", { call_id: "c1", outcome: "failure", error: { category: "policy-denial", reason: "denied by reviewer" } })],
      run(asked),
    );
    const state = approvalDecided(completedFirst, { allow: false });

    expect(state.entries[0]).toMatchObject({ outcome: "failure", denied: true });
  });

  it("still marks the call when the run has already ended before the decision is recorded", () => {
    // The server's events can overtake the answer to the decision request: by then the
    // run-terminated event has cleared the pending approval.
    const endedFirst = run(
      [
        ev("tool-call-completed", { call_id: "c1", outcome: "failure", error: { category: "policy-denial", reason: "denied by reviewer" } }),
        ev("run-terminated", { reason: "completed", turns_taken: 2 }),
      ],
      run(asked),
    );
    expect(endedFirst.pendingApproval).toBeUndefined();

    const state = approvalDecided(endedFirst, { allow: false }, "c1");

    expect(state.entries[0]).toMatchObject({ outcome: "failure", denied: true });
  });

  it("keeps the answer on the asking call when the run ended before it is recorded", () => {
    const ended = run([
      ev("tool-call-started", { call_id: "q1", tool_name: "ask_user" }),
      ev("question-asked", { request_id: "r1", questions: [{ text: "Which?", options: ["A", "B"] }] }),
      ev("tool-call-completed", { call_id: "q1", outcome: "success" }),
      ev("run-terminated", { reason: "completed", turns_taken: 2 }),
    ]);
    expect(ended.pendingQuestion).toBeUndefined();

    const state = questionAnswered(ended, ["A"], "q1");

    expect(state.entries[0]).toMatchObject({ answer: ["A"] });
  });

  it("does not mark an allowed call", () => {
    const state = approvalDecided(run(asked), { allow: true });

    expect(state.pendingApproval).toBeUndefined();
    expect(state.entries[0]).not.toHaveProperty("denied");
  });

  it("finds the call by tool name when the event has no call id", () => {
    const state = approvalDecided(
      run([
        ev("tool-call-started", { call_id: "c1", tool_name: "publish_note" }),
        ev("approval-requested", { request_id: "r1", tool_name: "publish_note", input_summary: "" }),
      ]),
      { allow: false },
    );

    expect(state.entries[0]).toMatchObject({ denied: true });
  });
});

describe("approval of an input a before-tool hook changed (ADR 0024 D7)", () => {
  const original = { path: "a.txt" };
  const changed = { path: "b.txt" };
  const started = [
    ev("tool-call-started", { call_id: "c0", tool_name: "write_file", input: { path: "other.txt" } }),
    ev("tool-call-started", { call_id: "c1", tool_name: "write_file", input: original }),
  ];
  const asked = (extra: Record<string, unknown>) =>
    run([
      ...started,
      ev("approval-requested", {
        request_id: "r1",
        call_id: "c1",
        tool_name: "write_file",
        input_summary: "path='b.txt'",
        ...extra,
      }),
    ]);

  it("asks about the changed input and shows it on that call's row", () => {
    const state = asked({ effective_input: changed });

    expect(state.pendingApproval?.inputSummary).toEqual(changed);
    expect(state.entries[1]).toMatchObject({ callId: "c1", input: changed });
  });

  it("leaves the row of another call as it was", () => {
    const before = run(started);
    const state = asked({ effective_input: changed });

    expect(state.entries[0]).toEqual(before.entries[0]);
  });

  it("counts an empty object as the changed input", () => {
    const state = asked({ effective_input: {} });

    expect(state.pendingApproval?.inputSummary).toEqual({});
    expect(state.entries[1]).toMatchObject({ input: {} });
  });

  it.each([
    ["null", { effective_input: null }],
    ["absent", {}],
  ])("keeps the started input when the field is %s", (_label, extra) => {
    const state = asked(extra);

    expect(state.pendingApproval?.inputSummary).toEqual(original);
    expect(state.entries).toEqual(run(started).entries);
  });
});

describe("question", () => {
  const asked = [
    ev("tool-call-started", { call_id: "c1", tool_name: "ask_user", input: {} }),
    ev("question-asked", { request_id: "q1", questions: [{ text: "Which?", options: ["A", "B"] }] }),
  ];

  it("records the answer on the tool row that asked", () => {
    const state = questionAnswered(run(asked), ["A", "B"]);

    expect(state.pendingQuestion).toBeUndefined();
    expect(state.entries[0]).toMatchObject({ kind: "tool", answer: ["A", "B"] });
  });

  it("still records the answer when the tool's result arrives before the answer is recorded", () => {
    const completedFirst = run(
      [ev("tool-call-completed", { call_id: "c1", outcome: "success", outputs: [{ kind: "text", text: "A" }] })],
      run(asked),
    );
    const state = questionAnswered(completedFirst, ["A"]);

    expect(state.entries[0]).toMatchObject({ outcome: "success", answer: ["A"] });
  });

  it("leaves the row alone when no tool is waiting", () => {
    const state = questionAnswered(run([ev("question-asked", { request_id: "q1", questions: [] })]), ["x"]);

    expect(state.pendingQuestion).toBeUndefined();
    expect(state.entries).toEqual([]);
  });
});
