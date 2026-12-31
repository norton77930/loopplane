/**
 * The states a conversation can be in, as a person reads them (issue #71).
 *
 * Eight states share one set of colours, one icon each and one word each. Colour
 * never carries a state alone: replying and tool running share the accent, and
 * waiting and limited share amber, so the word and the icon tell them apart.
 */

import type { ChatState, ClientEndCause, RunEndCause } from "./state/chat";

export type RunState =
  | "idle"
  | "streaming"
  | "tool"
  | "approval"
  | "completed"
  | "stopped"
  | "failed"
  | "limited";

export const RUN_STATES: readonly RunState[] = [
  "idle",
  "streaming",
  "tool",
  "approval",
  "completed",
  "stopped",
  "failed",
  "limited",
];

/** Translation key of the state's word. */
export function runStateKey(state: RunState): string {
  return `runState.${state}`;
}

/** The states a run can end in; only these are worth remembering after the run. */
export const ENDED_STATES: readonly RunState[] = ["completed", "stopped", "failed", "limited"];

export function isEndedState(value: unknown): value is Extract<RunState, "completed" | "stopped" | "failed" | "limited"> {
  return typeof value === "string" && (ENDED_STATES as readonly string[]).includes(value);
}

/** Which ending a run's reason stands for. A reply that was cut off is not completed. */
export function endedStateOf(
  reason: string | undefined,
  byUser?: boolean,
  cause?: RunEndCause | ClientEndCause,
): RunState {
  if (byUser) return "stopped";
  // Nobody pressed Stop: a rule kept the message from the model.
  if (cause === "prompt-blocked") return "failed";
  if (reason === "cancelled") return "stopped";
  if (reason === "natural-completion") {
    return cause === "output-limit" || cause === "context-too-long" ? "limited" : "completed";
  }
  if (reason === "turn-budget-exhausted" || reason === "budget-exceeded") return "limited";
  return "failed";
}

/** The state of the conversation a chat state describes. */
export function chatRunState(chat: ChatState): RunState {
  switch (chat.status) {
    case "error":
      return "failed";
    case "idle":
      return "idle";
    case "running": {
      if (chat.pendingApproval || chat.pendingQuestion) return "approval";
      const last = chat.entries[chat.entries.length - 1];
      return last?.kind === "tool" && last.outcome === undefined ? "tool" : "streaming";
    }
    case "terminated": {
      const ending = [...chat.entries].reverse().find((entry) => entry.kind === "terminated");
      return ending?.kind === "terminated" ? endedStateOf(ending.reason, ending.byUser, ending.cause) : "completed";
    }
  }
}
