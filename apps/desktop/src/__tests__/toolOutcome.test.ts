import { describe, expect, it } from "vitest";

import { failureCauseOf, type MessageListToolEntry } from "@loopplane/cowork-presentation";

import { createToolRowDescriber, toolOutcome } from "../toolOutcome";
import runtimeReasons from "./fixtures/runtime-reasons.json";

// The runtime's own words for the recorded reasons the rules read (research R1).
const DENIED = "denied by reviewer";
const QUOTED_DENIED = "'write_file' denied by reviewer";
const DISCONNECTED = "reviewer disconnected";
const UNANSWERED = "the question was not answered (no user attached or cancelled)";
const STOPPED = "cancelled before the tool finished";
const REPAIRED = "interrupted before completion; repaired on resume";

describe("toolOutcome (096 T010, research R1)", () => {
  it("reads a successful step as completed", () => {
    expect(toolOutcome({ outcome: "success" })).toBe("completed");
  });

  it("reads the runtime's denial as refused by you, with and without the in-memory flag", () => {
    expect(toolOutcome({ outcome: "failure", reason: DENIED })).toBe("refusedByYou");
    expect(toolOutcome({ outcome: "failure", reason: DENIED, denied: true })).toBe("refusedByYou");
  });

  it("reads the denial the workspace rules record, with the tool name in quotes, as refused by you", () => {
    // What the desktop window receives for a refused write, as recorded.
    expect(toolOutcome({ outcome: "failure", reason: QUOTED_DENIED })).toBe("refusedByYou");
    expect(toolOutcome({ outcome: "failure", reason: "'edit_file' denied by reviewer" })).toBe("refusedByYou");
    expect(toolOutcome({ outcome: "failure", reason: QUOTED_DENIED, denied: true })).toBe("refusedByYou");
  });

  it("does not read a longer sentence that contains the denial as a refusal", () => {
    expect(toolOutcome({ outcome: "failure", reason: `the model said: ${QUOTED_DENIED}` })).toBe("failed");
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

  it("reads a tool the run's cancel stopped as cancelled, live and when reopened (#68)", () => {
    expect(toolOutcome({ outcome: "failure", reason: STOPPED, cancelledHere: true })).toBe("cancelled");
    expect(toolOutcome({ outcome: "failure", reason: STOPPED })).toBe("cancelled");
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

describe("the tool row description (096 FR-005, FR-006)", () => {
  const t = (key: string) => key;
  const row = (extra: Partial<MessageListToolEntry>): MessageListToolEntry => ({
    kind: "tool",
    callId: "c1",
    name: "write_file",
    ...extra,
  });
  const describe_ = (locale: string, extra: Partial<MessageListToolEntry>, cancelled: string[] = []) =>
    createToolRowDescriber({ t, locale, cancelledCalls: new Set(cancelled) })(row(extra));

  const OUTSIDE = "path resolves outside the working scope";

  it.each([
    ["refused by you", { outcome: "failure", result: QUOTED_DENIED }, "tool.outcome.refusedByYou", "你已拒絕這個操作。"],
    [
      "refused outside the folder",
      { outcome: "failure", result: OUTSIDE, outOfScope: true },
      "tool.outcome.refusedOutside",
      "路徑超出已綁定資料夾的範圍。",
    ],
    ["cancelled", { outcome: "failure", result: DISCONNECTED }, "tool.outcome.cancelled", "等待你回應時已取消。"],
    [
      "failed with a recognised reason",
      { outcome: "failure", result: "cannot read a.txt: no such file or directory" },
      "tool.outcome.failed",
      "無法讀取 a.txt：找不到這個檔案或資料夾。",
    ],
  ] as const)("shows the reason of a step that is %s once, translated, and hides its result in zh-TW", (_name, entry, label, zh) => {
    expect(describe_("zh-TW", { ...entry })).toEqual({ label, reason: zh, result: null });
  });

  it.each([
    ["refused by you", { outcome: "failure", result: QUOTED_DENIED }, "tool.outcome.refusedByYou"],
    ["refused outside the folder", { outcome: "failure", result: OUTSIDE, outOfScope: true }, "tool.outcome.refusedOutside"],
    ["cancelled", { outcome: "failure", result: STOPPED }, "tool.outcome.cancelled"],
    ["failed", { outcome: "failure", result: "cannot read a.txt: no such file or directory" }, "tool.outcome.failed"],
  ] as const)("shows the reason of a step that is %s once, as written, and hides its result in English", (_name, entry, label) => {
    expect(describe_("en", { ...entry })).toEqual({ label, reason: entry.result, result: null });
  });

  it("says why a step failed on the row itself, and keeps the reason in the detail (#42)", () => {
    const blocked = { outcome: "failure", result: "blocked by the host" } as const;

    expect(describe_("en", { ...blocked, failure: "hook" })).toEqual({
      label: "toolRow.failed.hook",
      reason: blocked.result,
      result: null,
    });
    expect(describe_("en", { ...blocked, failure: { exitCode: 3 } }).label).toBe("toolRow.failed.exitCode");
    // The person's own refusal and a cancel keep their words.
    expect(describe_("en", { outcome: "failure", result: DENIED, failure: "reviewer" }).label).toBe("tool.outcome.refusedByYou");
    expect(describe_("en", { outcome: "failure", result: DISCONNECTED, failure: "nobody" }).label).toBe("tool.outcome.cancelled");
  });

  // The samples are pinned to the runtime by tests/contract/test_desktop_reason_fixture.py.
  it.each([
    ["denied-by-permission-rule", "rule"],
    ["denied-by-rule-named", "rule"],
    ["denied-earlier", "earlier"],
    ["network-disabled", "network"],
    ["no-folder", "noFolder"],
    ["no-person-reviewer", "nobody"],
    ["no-person-reviewer-named", "nobody"],
    ["cancelled-waiting", "nobody"],
    ["refused-by-person", "reviewer"],
    ["refused-by-person-named", "reviewer"],
    ["tool-unavailable-autonomous", "autonomous"],
    ["approval-handler-raised", "notAllowed"],
    ["file-not-found-read", "fileNotFound"],
    ["file-not-found-write", "fileNotFound"],
    ["file-not-found-edit", "fileNotFound"],
    ["changed-since-read-write", "fileChanged"],
    ["changed-since-read-edit", "fileChanged"],
  ])("knows the runtime's sentence %s as the cause %s", (id, cause) => {
    const reason = runtimeReasons.samples.find((sample) => sample.id === id)!.text;
    const category = id.startsWith("file-") ? "execution" : id.startsWith("changed-") ? "validation" : "policy-denial";

    expect(failureCauseOf({ outcome: "failure", error: { category, reason } }, "write_file")).toBe(cause);
  });

  it("words a step cancelled while it waited for the person in English too (#33)", () => {
    expect(describe_("en", { outcome: "failure", result: DISCONNECTED })).toEqual({
      label: "tool.outcome.cancelled",
      reason: "Cancelled while waiting for your answer.",
      result: null,
    });
  });

  it("shows a failure reason no matcher knows as written, once, in both languages", () => {
    const entry = { outcome: "failure", result: "old_string not found in a.txt" } as const;

    expect(describe_("zh-TW", { ...entry })).toEqual({ label: "tool.outcome.failed", reason: entry.result, result: null });
    expect(describe_("en", { ...entry })).toEqual({ label: "tool.outcome.failed", reason: entry.result, result: null });
  });

  it("leaves the result of a completed step as recorded, in both languages", () => {
    for (const locale of ["zh-TW", "en"]) {
      const description = describe_(locale, { outcome: "success", result: "ok" });

      expect(description).toEqual({ label: "tool.outcome.completed" });
      expect("result" in description).toBe(false);
    }
  });

  it("leaves a failed step with no recorded result without a reason or a result key", () => {
    for (const locale of ["zh-TW", "en"]) {
      expect(describe_(locale, { outcome: "failure" })).toEqual({ label: "tool.outcome.failed" });
    }
  });

  it("leaves a denied or cancelled step that has no result yet without a result key", () => {
    expect(describe_("zh-TW", { denied: true })).toEqual({ label: "tool.outcome.refusedByYou" });
    expect(describe_("zh-TW", {}, ["c1"])).toEqual({ label: "tool.outcome.cancelled" });
  });

  it("words a step the shared column says a stop cut as cancelled, not running", () => {
    const describe = createToolRowDescriber({ t, locale: "en", cancelledCalls: new Set() });

    expect(describe(row({}), { cancelled: true })).toEqual({ label: "tool.outcome.cancelled" });
    expect(describe(row({}), { cancelled: false })).toEqual({ label: "toolRow.state.running" });
  });
});
