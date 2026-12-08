import { describe, expect, it } from "vitest";

import { toolOutcome } from "../toolOutcome";

// The runtime's own words for the recorded reasons the rules read (research R1).
const DENIED = "denied by reviewer";
const DISCONNECTED = "reviewer disconnected";
const UNANSWERED = "the question was not answered (no user attached or cancelled)";
const REPAIRED = "interrupted before completion; repaired on resume";

describe("toolOutcome (096 T010, research R1)", () => {
  it("reads a successful step as completed", () => {
    expect(toolOutcome({ outcome: "success" })).toBe("completed");
  });

  it("reads the runtime's denial as refused by you, with and without the in-memory flag", () => {
    expect(toolOutcome({ outcome: "failure", reason: DENIED })).toBe("refusedByYou");
    expect(toolOutcome({ outcome: "failure", reason: DENIED, denied: true })).toBe("refusedByYou");
  });

  it("reads the live denial flag as refused by you before the runtime has answered", () => {
    expect(toolOutcome({ denied: true })).toBe("refusedByYou");
  });

  it("reads a scope refusal as refused outside the folder", () => {
    expect(
      toolOutcome({ outcome: "failure", reason: "path resolves outside the working scope", outOfScope: true }),
    ).toBe("refusedOutside");
  });

  it("reads a reviewer disconnect as cancelled", () => {
    expect(toolOutcome({ outcome: "failure", reason: DISCONNECTED })).toBe("cancelled");
  });

  it("reads an unanswered question as cancelled", () => {
    expect(toolOutcome({ outcome: "failure", reason: UNANSWERED })).toBe("cancelled");
  });

  it("reads a step with no result as cancelled when the run was cancelled in this window", () => {
    expect(toolOutcome({ cancelledHere: true })).toBe("cancelled");
  });

  it("leaves a step with no result and no cancel running", () => {
    expect(toolOutcome({})).toBe("running");
  });

  it("uses a recorded result over the cancel mark: the result is what a reopened conversation has", () => {
    expect(toolOutcome({ outcome: "failure", reason: DENIED, cancelledHere: true })).toBe("refusedByYou");
    expect(toolOutcome({ outcome: "success", cancelledHere: true })).toBe("completed");
  });

  it("reads the repair reason as failed", () => {
    expect(toolOutcome({ outcome: "failure", reason: REPAIRED })).toBe("failed");
  });

  it("reads any other failure as failed", () => {
    expect(toolOutcome({ outcome: "failure", reason: "cannot read a.txt: no such file or directory" })).toBe(
      "failed",
    );
    expect(toolOutcome({ outcome: "failure" })).toBe("failed");
  });

  it("takes the cancel before the denial when both match, in the order of R1", () => {
    expect(toolOutcome({ outcome: "failure", reason: DISCONNECTED, denied: true })).toBe("cancelled");
    expect(toolOutcome({ denied: true, cancelledHere: true })).toBe("cancelled");
  });

  it("does not read a successful result that happens to quote a reason as a refusal", () => {
    expect(toolOutcome({ outcome: "success", reason: DENIED })).toBe("completed");
    expect(toolOutcome({ outcome: "success", reason: DISCONNECTED })).toBe("completed");
  });
});
