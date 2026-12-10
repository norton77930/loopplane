import { describe, expect, it } from "vitest";

import { initialState, reduce, runSettled, userPrompt, type RawEvent } from "../state/chat";

const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });

// The clock is the client's own: the time a frame arrives, never a server timestamp, so a
// browser whose clock is off by minutes still shows true elapsed times.
describe("what the client notes about time", () => {
  it("notes when a run was sent, and forgets the old run's end", () => {
    const first = userPrompt(initialState, "one", 1_000);
    const ended = reduce(first, ev("run-terminated", { reason: "natural-completion", turns_taken: 1 }), 4_000);
    expect(ended.timing).toMatchObject({ runStartedAt: 1_000, runEndedAt: 4_000 });

    const second = userPrompt(ended, "two", 9_000);
    expect(second.timing?.runStartedAt).toBe(9_000);
    expect(second.timing?.runEndedAt).toBeUndefined();
  });

  it("notes when a tool call started, and its duration from the completed event", () => {
    const state = [
      ev("tool-call-started", { call_id: "c1", tool_name: "grep", input: {} }),
      ev("tool-call-completed", { call_id: "c1", outcome: "success", duration_seconds: 0.84 }),
    ].reduce((s, e, i) => reduce(s, e, 10_000 + i * 5_000), initialState);

    expect(state.timing?.calls.c1).toEqual({ startedAt: 10_000, durationMs: 840 });
  });

  it("measures a call by arrival when the completed event gives no duration", () => {
    const state = [
      ev("tool-call-started", { call_id: "c1", tool_name: "grep" }),
      ev("tool-call-completed", { call_id: "c1", outcome: "failure" }),
    ].reduce((s, e, i) => reduce(s, e, 2_000 + i * 3_000), initialState);

    expect(state.timing?.calls.c1?.durationMs).toBe(3_000);
  });

  it("notes the end of a run the client closed itself", () => {
    const running = userPrompt(initialState, "go", 5_000);
    const stopped = runSettled(running, { reason: "cancelled", source: "stop", byUser: true, at: 12_000 });

    expect(stopped.timing).toMatchObject({ runStartedAt: 5_000, runEndedAt: 12_000 });
  });

  it("leaves the entries as the events alone describe them", () => {
    const state = reduce(initialState, ev("tool-call-started", { call_id: "c1", tool_name: "echo" }), 7_000);

    expect(state.entries[0]).toEqual({ kind: "tool", callId: "c1", name: "echo" });
  });
});
