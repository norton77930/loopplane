// What the page says about a conversation that was forked from another one (ADR 0029 D11/D12).

import type { ConversationEntry } from "@loopplane/cowork-presentation";

import type { SessionSummary } from "./api/types";

type UserEntry = Extract<ConversationEntry, { kind: "user" }>;

/** Brought by the fork: read from the records, and older than the branch. */
const isCopied = (branch: SessionSummary, { position, at }: UserEntry) =>
  position !== undefined && at !== undefined && at < Date.parse(branch.created_at);

/** The entry that starts the first run which the fork did not bring; none without a copied one above it. */
export function newFromHere(session: SessionSummary | undefined, entries: readonly ConversationEntry[]): number | undefined {
  if (!session?.forked_from_session_id) return undefined;
  const copied = entries.map((entry) => entry.kind === "user" && isCopied(session, entry));
  const start = entries.findIndex((entry, index) => entry.kind === "user" && !copied[index]);
  return start > 0 && copied.slice(0, start).includes(true) ? start : undefined;
}

/** Whether nobody has written in the branch yet: its next message starts it. */
export function isUntouchedBranch(session: SessionSummary | undefined, entries: readonly ConversationEntry[]): boolean {
  if (!session?.forked_from_session_id) return false;
  return entries.every((entry) => entry.kind !== "user" || isCopied(session, entry));
}
