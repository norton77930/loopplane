/**
 * Where a conversation can be forked, and the number to send for it: that of a record, never the
 * place on the screen (ADR 0029 D11/D15). A fork copies whole runs, so any record of a run will do.
 */

import { runsOf, type ConversationRun } from "../activity";
import { lastRunOpen, type ConversationEntry } from "./chat";
import { textOf, type StoredItem } from "./storedMessages";

/** One message as the records have it now. */
export interface RecordedMessage {
  position: number;
  role: string;
  text: string;
  /** Only the beginning of its text was given. */
  cut?: boolean;
}

/** A blocked prompt leaves no record of its message. */
const wasBlocked = (run: ConversationRun) =>
  run.entries.some((entry) => entry.kind === "terminated" && entry.cause === "prompt-blocked");

/** Sent here, and nothing came of it: it may never have arrived. */
const mayBeLost = ({ user, entries }: ConversationRun) =>
  user !== undefined && user.position === undefined && entries.length === 1;

/** For each entry, whether it offers Fork: the messages of a run that is over. */
export function forkable(entries: readonly ConversationEntry[]): boolean[] {
  const runs = runsOf(entries);
  return runs.flatMap((run, at) => {
    const isLast = at === runs.length - 1;
    // The server refuses a last run without an ending. A message after it closes it.
    const unfinished = run.entries.some(
      (entry) => entry.kind === "past-ending" && (entry.ending === "cut-off" || entry.ending === "not-over"),
    );
    const over = !isLast || !(unfinished || lastRunOpen(run));
    const offered = over && !wasBlocked(run) && !mayBeLost(run);
    return run.entries.map((entry) => offered && (entry.kind === "user" || entry.kind === "assistant"));
  });
}

const positionOf = (entry: ConversationEntry | undefined) =>
  entry?.kind === "user" || entry?.kind === "assistant" ? entry.position : undefined;

const runAt = (runs: ConversationRun[], index: number) =>
  runs.find((run) => index >= run.start && index < run.start + run.entries.length);

/** The number an entry was read with, or else that of its run's message. */
export function shownPosition(entries: readonly ConversationEntry[], index: number): number | undefined {
  return positionOf(entries[index]) ?? positionOf(runAt(runsOf(entries), index)?.user);
}

/** The messages of a conversation read over the web, for `recordedPosition`. */
export function recordedMessages(items: readonly StoredItem[]): RecordedMessage[] {
  return items.flatMap((item) =>
    "blocks" in item ? [{ position: item.position, role: item.role, text: textOf(item.blocks) }] : [],
  );
}

/**
 * The number for an entry whose message was sent here, so that it was never read: found by its text
 * among the messages recorded since. A message may never have arrived, or somebody else may have
 * sent the same words, so it is given only when all the best ways to match them agree on it.
 */
export function recordedPosition(
  entries: readonly ConversationEntry[],
  index: number,
  records: readonly RecordedMessage[],
): number | undefined {
  const known = entries.reduce((most, entry) => Math.max(most, positionOf(entry) ?? 0), 0);
  const runs = runsOf(entries);
  const sent = runs.filter((run) => run.user && run.user.position === undefined && !wasBlocked(run));
  const chosen = sent.indexOf(runAt(runs, index)!);
  if (chosen < 0) return undefined;
  const recorded = records.filter((record) => record.role === "user" && record.position > known);

  // Something came of it, so it did arrive: that counts for more than any number of others.
  const weight = (run: ConversationRun) => (run.entries.length > 1 ? sent.length + 1 : 1);
  const before = bestMatches(sent, recorded, weight);
  const after = bestMatches([...sent].reverse(), [...recorded].reverse(), weight);
  /** The most that can match when nothing crosses from before (`s`, `r`) to after (`s2`, `r2`). */
  const joined = (s: number, r: number, s2: number, r2: number) =>
    before[s]![r]! + after[sent.length - s2]![recorded.length - r2]!;
  const best = before[sent.length]![recorded.length]!;
  const without = [...recorded, null].some((_, r) => joined(chosen, r, chosen + 1, r) === best);
  const found = recorded.filter(
    (record, r) =>
      isRecordOf(record, sent[chosen]!) && joined(chosen, r, chosen + 1, r + 1) + weight(sent[chosen]!) === best,
  );
  return !without && found.length === 1 ? found[0]!.position : undefined;
}

/** A hook can add text after the person's own. */
function isRecordOf(record: RecordedMessage, { user }: ConversationRun): boolean {
  const said = user!.text;
  return record.text === said || record.text.startsWith(`${said}\n`) || (record.cut === true && said.startsWith(record.text));
}

/** At `[s][r]`: the most that the first `s` sent and the first `r` recorded can match, in order. */
function bestMatches(sent: ConversationRun[], recorded: RecordedMessage[], weight: (run: ConversationRun) => number): number[][] {
  const best = [new Array<number>(recorded.length + 1).fill(0)];
  sent.forEach((run, s) => {
    const row = [0];
    recorded.forEach((record, r) => {
      const matched = isRecordOf(record, run) ? best[s]![r]! + weight(run) : 0;
      row.push(Math.max(matched, best[s]![r + 1]!, row[r]!));
    });
    best.push(row);
  });
  return best;
}
