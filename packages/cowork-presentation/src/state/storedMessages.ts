/**
 * A conversation read from its records (`GET /v1/sessions/{id}/messages`, ADR 0029 D1), as the
 * entries a live one draws: what was said before and what is said next are then one list.
 */

import { runsOf } from "../activity";
import { endedStateOf } from "../runState";
import {
  initialState,
  failureOf,
  isScopeRefusal,
  lastRunOpen,
  lastRunOver,
  resultOf,
  type ChatState,
  type ConversationEntry,
  type PastEnding,
  type RawEvent,
  type SentFile,
} from "./chat";

type StoredBlock =
  | { kind: "text"; text: string }
  | { kind: "image"; format: string }
  | { kind: "document"; format: string; name?: string | null }
  | { kind: "attached-file" }
  | { kind: "tool-call"; call_id: string; tool_name: string; input: Record<string, unknown> }
  | {
      kind: "tool-result";
      call_id: string;
      outcome: "success" | "failure";
      outputs: Array<{ kind: "text"; text: string } | { kind: "image"; format: string }>;
      error?: { category: string; reason: string } | null;
      artifact_reference?: string | null;
    };

export type StoredItem =
  | { position: number; recorded_at: string; role: "user" | "assistant" | "tool"; blocks: StoredBlock[] }
  | { position: number; recorded_at: string; ended: string; turns_taken: number };

export interface StoredConversation {
  /** A message can be sent to it. */
  open: boolean;
  /** A run of it is under way in the server, so a last run without an ending is not cut off. */
  running: boolean;
  /** False: this server keeps no conversations, so no items does not mean nothing was said. */
  stored: boolean;
  items: StoredItem[];
}

/** The words of a message, without its files. */
export const textOf = (blocks: readonly StoredBlock[]): string =>
  blocks.flatMap((block) => (block.kind === "text" ? [block.text] : [])).join("\n\n");

function fileOf(block: StoredBlock): SentFile[] {
  switch (block.kind) {
    case "image":
      return [{ kind: "picture", format: block.format }];
    case "document":
      return [block.name || { kind: "file" }];
    case "attached-file":
      return [{ kind: "file" }];
    default:
      return [];
  }
}

/** How a run read from its record ended, or nothing when it ended well. */
export function pastEndingOf(reason: string): PastEnding | undefined {
  const state = endedStateOf(reason);
  if (state === "completed") return undefined;
  return state === "stopped" || state === "limited" ? state : "failed";
}

/** A newer server can send kinds of items and blocks not known here: those are passed over. */
export function chatFromMessages({ open, running, items }: Omit<StoredConversation, "stored">): ChatState {
  let entries: ConversationEntry[] = [];
  let underWay = false;
  let replied = false;

  const end = (ending: PastEnding | undefined) => {
    if (ending) entries.push({ kind: "past-ending", ending, replied });
    else ({ entries } = lastRunOver({ entries }));
    underWay = false;
    replied = false;
  };

  for (const item of items) {
    if ("ended" in item) {
      // Without a run it is of one that never had a message, such as a prompt a rule blocked.
      if (underWay) end(pastEndingOf(item.ended));
      continue;
    }
    if (item.role !== "user" && item.role !== "assistant" && item.role !== "tool") continue;
    if (item.role === "user") {
      if (underWay) end("cut-off");
      const at = Date.parse(item.recorded_at);
      const files = item.blocks.flatMap(fileOf);
      entries.push({
        kind: "user",
        text: textOf(item.blocks),
        ...(files.length > 0 ? { files } : {}),
        ...(Number.isFinite(at) ? { at } : {}),
        position: item.position,
      });
      underWay = true;
      replied = false;
      continue;
    }
    // A result alone starts nothing: a repaired one can stand after the run's own ending.
    if (item.role === "assistant") underWay = true;
    for (const block of item.blocks) {
      if (block.kind === "text" && block.text) {
        entries.push({ kind: "assistant", text: block.text, position: item.position });
        replied = true;
      } else if (block.kind === "tool-call") {
        entries.push({ kind: "tool", callId: block.call_id, name: block.tool_name, input: block.input });
      } else if (block.kind === "tool-result") {
        const done = {
          outcome: block.outcome,
          ...(block.artifact_reference ? { artifactReference: block.artifact_reference } : {}),
          ...resultOf(block),
          ...(isScopeRefusal(block) ? { outOfScope: true as const } : {}),
        };
        // An id can come back in a later run, so the result belongs to the latest call without one.
        let at = entries.length - 1;
        for (; at >= 0; at--) {
          const entry = entries[at];
          if (entry?.kind === "tool" && entry.callId === block.call_id && entry.outcome === undefined) break;
        }
        const call = entries[at];
        if (call?.kind === "tool") entries[at] = { ...call, ...done, ...failureOf(block, call.name) };
        // Its call is not in the records: the id is all there is to name it by.
        else entries.push({ kind: "tool", callId: block.call_id, name: block.call_id, ...done, ...failureOf(block, "") });
      }
    }
  }
  // After a stop, a run can still be ending in a conversation that takes no message any more.
  if (underWay && !(open && running)) end(running ? "not-over" : "cut-off");
  return { ...initialState, entries, status: lastRunOpen({ entries }) ? "running" : "idle" };
}

/**
 * Whether a frame of the event stream is about something the records already gave. A stream opened
 * after the read can start with frames of the time before it: `until` is the time of the last
 * record (ms), and `chat` is what is shown now. What still waits for the person is never dropped.
 * `sentSince` says that a message was sent here after the read: the last run is then newer than
 * every record, which its own time cannot show when this device's clock is behind the server's.
 */
export function wasAlreadyRead(chat: ChatState, event: RawEvent, until: number, sentSince = false): boolean {
  const at = Date.parse(event.occurred_at ?? "");
  const runs = runsOf(chat.entries);
  const lastRun = runs[runs.length - 1];
  const open = lastRunOpen(chat);
  const openCall = (callId?: string) =>
    open &&
    lastRun!.entries.some(
      (entry) => entry.kind === "tool" && entry.outcome === undefined && (callId === undefined || entry.callId === callId),
    );
  const callId = (event.payload as { call_id?: string } | undefined)?.call_id;
  if (event.type === "tool-call-started" && openCall(callId)) return true;
  if (!(at <= until)) return false;
  // Of an earlier run, or of a last one that is over: the records gave all there is of it.
  if (sentSince || !open || at < (lastRun?.user?.at ?? at)) return true;
  switch (event.type) {
    case "assistant-output-increment":
    case "assistant-reasoning-increment":
    case "tool-call-started":
      return true;
    case "approval-requested":
    case "question-asked":
      // Its call has a result: nobody waits for an answer any more.
      return !openCall(callId);
    default:
      // Also the end of this run: the records did not have it, or the run would not be open.
      return false;
  }
}
