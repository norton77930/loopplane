import { describe, expect, it } from "vitest";

import { titleFromPrompt } from "../state/sessions";

describe("titleFromPrompt", () => {
  it("keeps 80 characters and marks the cut", () => {
    expect(titleFromPrompt("a".repeat(80))).toBe("a".repeat(80));
    expect(titleFromPrompt("a".repeat(81))).toBe(`${"a".repeat(80)}…`);
  });

  it("counts whole characters, so an emoji at the limit is not cut in half", () => {
    expect(titleFromPrompt(`${"a".repeat(79)}🧪`)).toBe(`${"a".repeat(79)}🧪`);
    expect(titleFromPrompt(`${"a".repeat(79)}🧪b`)).toBe(`${"a".repeat(79)}🧪…`);
    expect(titleFromPrompt("🧪".repeat(81))).toBe(`${"🧪".repeat(80)}…`);
  });
});
