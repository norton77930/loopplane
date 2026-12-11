import { describe, expect, it } from "vitest";

import { initialState, reduce, runSettled, streamOpened, userPrompt, type ChatState } from "../state/chat";

describe("runSettled", () => {
  const running: ChatState = userPrompt(initialState, "go");

  it("ends a running run once and leaves a run the stream already ended alone", () => {
    const settled = runSettled(running, { reason: "cancelled", source: "stop", byUser: true });
    expect(settled.status).toBe("terminated");
    expect(settled.entries.at(-1)).toEqual({ kind: "terminated", reason: "cancelled", source: "stop", byUser: true });

    const streamed = reduce(running, { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    expect(runSettled(streamed, { reason: "natural-completion", turns: 1, source: "outcome" })).toBe(streamed);
  });

  it("does not touch a connection error the user is retrying", () => {
    const errored: ChatState = { ...running, status: "error" };
    expect(runSettled(errored, { reason: "natural-completion", turns: 1, source: "outcome" })).toBe(errored);
  });

  it("lets a late run-terminated replace the inferred line instead of adding one", () => {
    const stopped = runSettled(running, { reason: "cancelled", source: "stop", byUser: true });
    const late = reduce(stopped, { type: "run-terminated", payload: { reason: "cancelled", turns_taken: 2 } });
    expect(late.entries.filter((entry) => entry.kind === "terminated")).toEqual([
      { kind: "terminated", reason: "cancelled", turns: 2, byUser: true },
    ]);
  });

  it("puts output that arrives after the submit's outcome before the inferred line, until a new stream opens", () => {
    const settled = runSettled(running, { reason: "natural-completion", turns: 1, source: "outcome" });
    const late = reduce(settled, { type: "assistant-output-increment", payload: { text: "hi" } });
    expect(late.entries.map((entry) => entry.kind)).toEqual(["user", "assistant", "terminated"]);

    // A reopened stream carries only new runs: the earlier line is final and stays put.
    const reopened = streamOpened(userPrompt(settled, "again"));
    const next = reduce(reopened, { type: "assistant-output-increment", payload: { text: "two" } });
    expect(next.entries.map((entry) => entry.kind)).toEqual(["user", "terminated", "user", "assistant"]);
  });
});
