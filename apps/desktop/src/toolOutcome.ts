/**
 * The outcome word of a tool step row (spec 096 FR-001 to FR-004; research R1).
 *
 * The outcome is decided from recorded data only, so it is the same while a
 * conversation runs and when it is reopened. The checkpoint keeps the error's
 * category and reason text and nothing else about a refusal or a cancel, so those
 * are read from the reason text. The words beside a failed step can differ: what
 * refused the call is only in the live event (ADR 0035), so a step that a hook or a
 * host's own policy refused names it while it runs and reads "Not allowed" later.
 * The two things only this window knows (the person's Deny click and a Stop run)
 * are read as the same outcomes the recorded reasons would give.
 */

import {
  failureWords,
  type DescribeToolRow,
  type MessageListToolEntry,
  type ToolRowContext,
} from "@loopplane/cowork-presentation";

import { reasonId, translateReason } from "./reasons";

export type ToolOutcome =
  | "completed"
  | "refusedByYou"
  | "refusedOutside"
  | "failed"
  | "cancelled";

/**
 * The runtime's reasons for a step that ended because the person was gone or said no, named by
 * the matchers of `reasons.ts` so the sentences are written down once. A refusal comes with and
 * without the tool name in quotes (`'write_file' denied by reviewer`).
 */
const REFUSED_REASON_IDS: ReadonlySet<string> = new Set(["refused-by-person", "refused-by-person-named"]);
const CANCELLED_REASON_IDS: ReadonlySet<string> = new Set([
  "cancelled-waiting",
  "cancelled-running",
  "question-unanswered",
]);

function reasonIn(ids: ReadonlySet<string>, reason: string | undefined): boolean {
  if (reason === undefined) return false;
  const id = reasonId(reason);
  return id !== undefined && ids.has(id);
}

export interface ToolStep {
  /** Absent while the step has no result. */
  outcome?: "success" | "failure";
  /** The reason text the runtime recorded for a failed step. */
  reason?: string;
  /** The call was refused for a path outside the bound folder (the shared `isScopeRefusal` verdict). */
  outOfScope?: boolean;
  /** The person clicked Deny in this window. */
  denied?: boolean;
  /** The run was cancelled in this window while the step had no result. */
  cancelledHere?: boolean;
}

/**
 * The outcome of a step, by the rules of research R1 in their order. A step with no
 * result that nothing has ended is still `running`.
 */
export function toolOutcome(step: ToolStep): ToolOutcome | "running" {
  if (step.outcome === undefined) {
    if (step.cancelledHere) return "cancelled";
    return step.denied ? "refusedByYou" : "running";
  }
  const reason = step.outcome === "failure" ? step.reason : undefined;
  if (reasonIn(CANCELLED_REASON_IDS, reason)) return "cancelled";
  if (step.denied || reasonIn(REFUSED_REASON_IDS, reason)) return "refusedByYou";
  if (step.outcome === "failure" && step.outOfScope) return "refusedOutside";
  return step.outcome === "success" ? "completed" : "failed";
}

type Translate = (key: string, values?: Record<string, string>) => string;

/**
 * The `describeToolRow` the desktop gives the shared message list: the outcome in the
 * window's language and, for a step that did not complete, the runtime's reason in it.
 */
export function createToolRowDescriber(options: {
  t: Translate;
  locale: string;
  /** Calls that had no result when the person stopped the run. */
  cancelledCalls: ReadonlySet<string>;
}): DescribeToolRow {
  const { t, locale, cancelledCalls } = options;
  return (tool: MessageListToolEntry, context?: ToolRowContext) => {
    const outcome = toolOutcome({
      ...(tool.outcome ? { outcome: tool.outcome } : {}),
      ...(tool.outcome === "failure" && tool.result !== undefined ? { reason: tool.result } : {}),
      ...(tool.outOfScope ? { outOfScope: true } : {}),
      ...(tool.denied ? { denied: true } : {}),
      // Stopped in this window, or the run ended with the step still open (stopped remotely, failed
      // or lost): either way no result is coming.
      ...(cancelledCalls.has(tool.callId) || context?.cancelled ? { cancelledHere: true } : {}),
    });
    switch (outcome) {
      case "running":
        return { label: t("toolRow.state.running") };
      case "completed":
        // A question the person answered keeps its answer in the row's detail.
        return {
          label: t("tool.outcome.completed"),
          ...(tool.answer ? { reason: t("toolRow.answered", { answer: tool.answer.join(", ") }) } : {}),
        };
      default: {
        // A failed step says why in a few words, when there are words for it (#42).
        const label =
          outcome === "failed" && tool.failure !== undefined ? failureWords(tool.failure, t) : t(`tool.outcome.${outcome}`);
        // The reason line is the recorded sentence (translated in Traditional Chinese, as
        // written in English), so the result section would say it a second time, in English.
        return tool.outcome === "failure" && tool.result
          ? { label, reason: translateReason(tool.result, locale), result: null }
          : { label };
      }
    }
  };
}
