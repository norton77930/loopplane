/**
 * What the conversation list shows besides a title: the day it falls under, its
 * time, and what this device remembers of how its last run ended and in which folder.
 *
 * The host lists a conversation's id and title (and, on the web, when it was last
 * active). It does not say how a run ended or which folder it used, so the app
 * notes both when it sees them. The note is presentation memory on this device,
 * like the theme choice; it is never sent anywhere and never read as a fact about
 * the conversation beyond "this is how it looked when it was last seen here".
 */

import { isEndedState, type RunState } from "./runState";

export type ConversationGroupKey = "today" | "yesterday" | "earlier";

export const CONVERSATION_GROUP_KEY: Record<ConversationGroupKey, string> = {
  today: "conversations.today",
  yesterday: "conversations.yesterday",
  earlier: "conversations.earlier",
};

export interface ConversationGroup<T> {
  key: ConversationGroupKey;
  items: T[];
}

const DAY_MS = 86_400_000;

function localDayDiff(now: Date, then: Date): number {
  const a = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const b = new Date(then.getFullYear(), then.getMonth(), then.getDate()).getTime();
  return Math.round((a - b) / DAY_MS);
}

/** The group a moment falls under, by the viewer's local day. An unknown moment is "earlier". */
export function conversationGroupOf(at: Date | null, now: Date = new Date()): ConversationGroupKey {
  if (!at || Number.isNaN(at.getTime())) return "earlier";
  const diff = localDayDiff(now, at);
  return diff <= 0 ? "today" : diff === 1 ? "yesterday" : "earlier";
}

/** Today / Yesterday / Earlier; input order is kept inside a group and empty groups are left out. */
export function groupConversations<T extends { at: Date | null }>(
  items: readonly T[],
  now: Date = new Date(),
): ConversationGroup<T>[] {
  const buckets: Record<ConversationGroupKey, T[]> = { today: [], yesterday: [], earlier: [] };
  for (const item of items) buckets[conversationGroupOf(item.at, now)].push(item);
  return (["today", "yesterday", "earlier"] as ConversationGroupKey[])
    .filter((key) => buckets[key].length > 0)
    .map((key) => ({ key, items: buckets[key] }));
}

/** "14:20" for today and yesterday, "Dec 6" / "12月6日" for earlier days; empty when the time is unknown. */
export function formatConversationTime(at: Date | null, locale: string, now: Date = new Date()): string {
  if (!at || Number.isNaN(at.getTime())) return "";
  try {
    if (conversationGroupOf(at, now) === "earlier") {
      return new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(at);
    }
    return new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(at);
  } catch {
    return "";
  }
}

/** "Fri, Dec 18 09:12" / "12月18日 週五 09:12", or only "09:12" on the same day as `previous` (ms). */
export function formatMessageTime(at: number, locale: string, previous?: number): string {
  const date = new Date(at);
  const time = new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(date);
  if (previous !== undefined && new Date(previous).toDateString() === date.toDateString()) return time;
  const day = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(date);
  const weekday = new Intl.DateTimeFormat(locale, { weekday: "short" }).format(date);
  return locale === "zh-TW" ? `${day} ${weekday} ${time}` : `${weekday}, ${day} ${time}`;
}

/** "Dec 25 10:05" / "12月25日 10:05". */
export function formatReopenedAt(at: number, locale: string): string {
  return `${new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(at)} ${formatMessageTime(at, locale, at)}`;
}

// ---- What this device remembers ------------------------------------------------
// The desktop app keeps it in `localStorage`, the web app in the tab's `sessionStorage` (#86).

export const CONVERSATION_NOTES_KEY = "loopplane-conversation-notes";

export interface ConversationNote {
  /** When this device last saw the conversation active (epoch ms). */
  at?: number;
  /** How its last run ended; a run in progress is never remembered, it would be stale after a restart. */
  state?: Extract<RunState, "completed" | "stopped" | "failed" | "limited">;
  /** The folder label its last run used. */
  folder?: string;
}

export type ConversationNotes = Record<string, ConversationNote>;

function cleanNote(value: unknown): ConversationNote | null {
  if (typeof value !== "object" || value === null) return null;
  const raw = value as Record<string, unknown>;
  const note: ConversationNote = {};
  if (typeof raw.at === "number" && Number.isFinite(raw.at)) note.at = raw.at;
  if (isEndedState(raw.state)) note.state = raw.state;
  if (typeof raw.folder === "string" && raw.folder.trim()) note.folder = raw.folder;
  return Object.keys(note).length > 0 ? note : null;
}

export function readConversationNotes(storage?: Pick<Storage, "getItem">): ConversationNotes {
  try {
    const raw = (storage ?? localStorage).getItem(CONVERSATION_NOTES_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return {};
    const notes: ConversationNotes = {};
    for (const [id, value] of Object.entries(parsed)) {
      const note = cleanNote(value);
      if (note) notes[id] = note;
    }
    return notes;
  } catch {
    return {};
  }
}

export function writeConversationNotes(notes: ConversationNotes, storage?: Pick<Storage, "setItem">): void {
  try {
    (storage ?? localStorage).setItem(CONVERSATION_NOTES_KEY, JSON.stringify(notes));
  } catch {
    // Presentation memory is optional.
  }
}
