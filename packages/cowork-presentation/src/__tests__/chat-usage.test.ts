import { describe, expect, it } from "vitest";

import { initialState, reduce, type TokenUsage } from "../state/chat";

const completed = (usage: TokenUsage) => ({ type: "turn-completed", payload: { usage } });

describe("token usage of a conversation", () => {
  // ADR 0033: cache writes are summed; an event from before the field reads as 0.
  it("adds up cache writes, and reads a missing count as none", () => {
    const older = { input_tokens: 10, output_tokens: 1, cached_tokens: 0, reasoning_tokens: 0 };
    let state = reduce(initialState, completed(older));
    expect(state.usage.total.cache_write_tokens).toBe(0);

    state = reduce(state, completed({ ...older, input_tokens: 20, cache_write_tokens: 8 }));
    state = reduce(state, completed(older));

    expect(state.usage.total).toEqual({
      input_tokens: 40,
      output_tokens: 3,
      cached_tokens: 0,
      reasoning_tokens: 0,
      cache_write_tokens: 8,
    });
  });
});
