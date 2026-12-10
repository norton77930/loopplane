// Plays a capture run into a surface's scripted host (issue #72).

import type { RawEvent } from "../../state/chat";
import type { CaptureRun } from "./states";

export interface PlayedEnd {
  termination_reason: string;
  turns_taken: number;
}

/**
 * Emit the run's events in order, then its `run-terminated`. A run with no end never
 * settles, so the app stays in the running state it was left in (a tool, an approval).
 */
export async function playRun(run: CaptureRun, emit: (event: RawEvent) => void): Promise<PlayedEnd> {
  for (const event of run.events) {
    emit(event);
    await new Promise((resolve) => setTimeout(resolve, 15));
  }
  if (!run.end) return new Promise<PlayedEnd>(() => undefined);
  emit({ type: "run-terminated", payload: { reason: run.end.reason, turns_taken: run.end.turns } });
  return { termination_reason: run.end.reason, turns_taken: run.end.turns };
}

/** Timestamps for the fixture's day groups, counted back from now so the app's own grouping agrees. */
export function fixtureTime(group: string, index: number): string {
  const minute = 60_000;
  const back = group === "today" ? (index + 1) * 5 : group === "yesterday" ? (24 + index) * 60 : (24 * 6 + index) * 60;
  return new Date(Date.now() - back * minute).toISOString();
}
