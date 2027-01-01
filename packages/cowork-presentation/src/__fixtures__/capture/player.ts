// Plays a capture run into a surface's scripted host (issue #72).

import { writeConversationNotes, type ConversationNotes } from "../../conversations";
import type { RawEvent } from "../../state/chat";
import { ADVANCE, advanceClock } from "./clock";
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
    if (event.type === ADVANCE) {
      advanceClock((event.payload as { ms: number }).ms);
      continue;
    }
    emit(event);
    await new Promise((resolve) => setTimeout(resolve, 15));
  }
  if (!run.end) return new Promise<PlayedEnd>(() => undefined);
  const { reason, turns, cause } = run.end;
  emit({ type: "run-terminated", payload: { reason, turns_taken: turns, ...(cause ? { cause } : {}) } });
  return { termination_reason: run.end.reason, turns_taken: run.end.turns };
}

/**
 * One play for each send of a capture run: its earlier turns, which complete, then the run.
 * It also gives the capture script `window.captureLater()`, for what arrives while the run waits.
 */
export function turnPlayer(run: CaptureRun): (emit: (event: RawEvent) => void) => Promise<PlayedEnd> {
  let sent = 0;
  return (emit) => {
    const { later } = run;
    if (later) Object.assign(globalThis, { captureLater: () => void playRun({ prompt: "", events: later }, emit) });
    const turn = run.earlier?.[sent++];
    return playRun(turn ? { ...turn, end: { reason: "natural-completion", turns: 1 } } : run, emit);
  };
}

/** Timestamps for the fixture's day groups, counted back from now so the app's own grouping agrees. */
export function fixtureTime(group: string, index: number): string {
  const minute = 60_000;
  const back = group === "today" ? (index + 1) * 5 : group === "yesterday" ? (24 + index) * 60 : (24 * 6 + index) * 60;
  return new Date(Date.now() - back * minute).toISOString();
}

/** Id of the fixture conversation the scripted run plays in: the first one in the list. */
export const CURRENT_CONVERSATION = "conversation-current";

/** The id a fixture conversation has in the scripted host's list. */
export function fixtureConversationId(index: number): string {
  return index === 0 ? CURRENT_CONVERSATION : `conversation-${index + 1}`;
}

/**
 * What a device that had used these conversations would have noted about them (time, how
 * their runs ended, and for the desktop the folder), stored where the app reads it. The
 * first one is the open conversation: its run is the one the scripted host plays.
 */
export function seedConversationNotes(
  conversations: { group: string; state: string; folder: string | null }[],
  options: { folders: boolean; storage?: Storage },
): void {
  const notes: ConversationNotes = {};
  conversations.forEach((conversation, index) => {
    const ended = ["completed", "stopped", "failed", "limited"].includes(conversation.state);
    notes[fixtureConversationId(index)] = {
      at: Date.parse(fixtureTime(conversation.group, index)),
      ...(ended ? { state: conversation.state as "completed" } : {}),
      ...(options.folders && conversation.folder ? { folder: conversation.folder } : {}),
    };
  });
  writeConversationNotes(notes, options.storage);
}
