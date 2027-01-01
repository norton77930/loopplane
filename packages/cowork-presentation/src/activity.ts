/**
 * What the activity column shows, worked out from the conversation's own records (issue #71).
 *
 * Nothing here is a new event or a new field of one: the one-line result, the target, the
 * limit and the files list are read from the input a call started with and the text it
 * returned, which the events already carry. Words are not chosen here; the parts that need
 * one come back as data and the component says them in the reader's language.
 */

import { endedStateOf, type RunState } from "./runState";
import type { ChatState, ConversationEntry } from "./state/chat";

export type ToolRecord = Extract<ConversationEntry, { kind: "tool" }>;

/** One run of a conversation: the message that started it and all that came of it. */
export interface ConversationRun {
  /** Absent for what stands before the first message. */
  user?: Extract<ConversationEntry, { kind: "user" }>;
  /** Where it starts in the conversation's entries. */
  start: number;
  entries: ConversationEntry[];
}

export function runsOf(entries: readonly ConversationEntry[]): ConversationRun[] {
  const runs: ConversationRun[] = [];
  entries.forEach((entry, index) => {
    if (entry.kind === "user") runs.push({ user: entry, start: index, entries: [entry] });
    else if (runs.length === 0) runs.push({ start: index, entries: [entry] });
    else runs[runs.length - 1]!.entries.push(entry);
  });
  return runs;
}

/** Whether this run ended by being stopped, so a call it left open was cancelled. */
export function wasStopped(run: ConversationRun): boolean {
  return run.entries.some((entry) =>
    entry.kind === "past-ending"
      ? entry.ending === "stopped"
      : entry.kind === "terminated" && endedStateOf(entry.reason, entry.byUser, entry.cause) === "stopped",
  );
}

/** How the run's last tool results read in one line. `text` is the tool's own words. */
export type ResultSummary =
  | { kind: "matches"; matches: number; files: number }
  | { kind: "lines"; n: number }
  | { kind: "files"; n: number }
  | { kind: "wrote"; n: number }
  | { kind: "edited" }
  | { kind: "none" }
  | { kind: "done" }
  | { kind: "text"; text: string };

const lines = (output: string): string[] =>
  output
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);

const CONTENT_LINE = /^(.+?):(\d+): /;
const COUNT_LINE = /^(.+): (\d+)$/;
// The first line of a grep result whose search went past a line.
const LINES_LEFT_OUT = "not searched, too long for this pattern: ";

/** One line for what a successful call returned; the rules follow what each tool writes. */
export function summarizeResult(name: string, input: Record<string, unknown> | undefined, output: string | undefined): ResultSummary {
  const rows = output ? lines(output) : [];
  if (rows.length === 0) return { kind: "done" };
  const first = rows[0] as string;
  if (name === "grep" && rows.length > 1 && first.startsWith(LINES_LEFT_OUT)) {
    const rest = summarizeResult(name, input, rows.slice(1).join("\n"));
    // "No matches" would claim too much here.
    return rest.kind === "none" ? { kind: "text", text: first } : rest;
  }
  switch (name) {
    case "grep":
    case "search_files": {
      if (/^no (matches|files)\b/i.test(first)) return { kind: "none" };
      if (rows.every((row) => CONTENT_LINE.test(row))) {
        return { kind: "matches", matches: rows.length, files: new Set(rows.map((row) => CONTENT_LINE.exec(row)![1])).size };
      }
      if (rows.every((row) => COUNT_LINE.test(row))) {
        return { kind: "matches", matches: rows.reduce((sum, row) => sum + Number(COUNT_LINE.exec(row)![2]), 0), files: rows.length };
      }
      if (input?.output_mode === "files_with_matches") return { kind: "files", n: rows.length };
      return { kind: "text", text: first };
    }
    case "glob_files":
      return /^no files\b/i.test(first) ? { kind: "none" } : { kind: "files", n: rows.length };
    case "web_search":
      return rows.length === 1 && /^no results for (['"]).*\1$/i.test(first) ? { kind: "none" } : { kind: "text", text: first };
    case "read_file":
      // Blank lines are part of a file, so count them; only the final newline is not a line.
      return { kind: "lines", n: (output as string).replace(/\r?\n$/, "").split(/\r?\n/).length };
    case "write_file": {
      const wrote = /^wrote (\d+) characters/i.exec(first);
      return wrote ? { kind: "wrote", n: Number(wrote[1]) } : { kind: "text", text: first };
    }
    case "edit_file":
      return /^edited /i.test(first) ? { kind: "edited" } : { kind: "text", text: first };
    case "run_command":
      // What a command ends with is its verdict ("200 passed").
      return { kind: "text", text: rows[rows.length - 1] as string };
    default:
      return { kind: "text", text: first };
  }
}

/** The first line of a failure's reason. */
export function firstLine(text: string | undefined): string | undefined {
  return text ? lines(text)[0] : undefined;
}

// ---- Target and limit, from the call's input --------------------------------

/** What the call acts on, in a few words: a command, a path, a pattern in a path. */
export function describeTarget(input: Record<string, unknown> | undefined, inWord: string): string {
  if (!input) return "";
  const text = (key: string): string | undefined => {
    const value = input[key];
    return typeof value === "string" && value.trim() ? value.trim() : undefined;
  };
  const pattern = text("pattern");
  const path = text("path");
  if (pattern && path) return `${pattern} ${inWord} ${path}`;
  for (const key of ["command", "path", "pattern", "url", "query", "name"]) {
    const found = text(key);
    if (found) return found;
  }
  for (const value of Object.values(input)) {
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

/**
 * The limit a call was given, when its input says so in a unit it names. No built-in tool
 * sends one today (a limit is set by the host that runs it), so this stays empty until one does.
 */
export function limitOf(input: Record<string, unknown> | undefined): number | undefined {
  if (!input) return undefined;
  const seconds = [input.timeout_seconds, input.timeout_s].find((value) => typeof value === "number") as number | undefined;
  if (seconds !== undefined) return seconds > 0 ? seconds * 1000 : undefined;
  const ms = input.timeout_ms;
  return typeof ms === "number" && ms > 0 ? ms : undefined;
}

// ---- Entries ----------------------------------------------------------------

export type EntryState = "running" | "waiting" | "success" | "failure" | "denied" | "outOfScope" | "answered" | "interrupted" | "noResult";

/** The icon a tool entry carries: the run states' own marks, so one set of shapes serves both. */
export const ENTRY_MARK: Record<EntryState, RunState> = {
  running: "tool",
  waiting: "approval",
  success: "completed",
  answered: "completed",
  failure: "failed",
  denied: "stopped",
  outOfScope: "limited",
  interrupted: "stopped",
  noResult: "stopped",
};

/**
 * What a call is, as a person reads it. A denial or an answer is the person's own act, so it
 * outranks "success"; a scope refusal is a failure the host asked to see apart from a broken
 * tool; a call with no result in a run that has ended was interrupted, not still running.
 */
export function entryState(entry: ToolRecord, chat: ChatState, showScopeRefusals?: boolean): EntryState {
  if (entry.denied) return "denied";
  if (entry.outcome === "failure" && showScopeRefusals && entry.outOfScope) return "outOfScope";
  if (entry.outcome === "failure") return "failure";
  if (entry.answer) return "answered";
  if (entry.outcome === "success") return "success";
  if (chat.pendingApproval?.callId === entry.callId) return "waiting";
  if (!inCurrentRun(entry, chat)) return "interrupted";
  if (chat.status === "running") return "running";
  // Read while its run still went on: how the call came out is not known.
  const last = chat.entries[chat.entries.length - 1];
  return last?.kind === "past-ending" && last.ending === "not-over" ? "noResult" : "interrupted";
}

/**
 * Whether a call belongs to the run now going: it sits after the last message the person
 * sent. A call left open by an earlier run that was stopped is over, not running.
 */
function inCurrentRun(entry: ToolRecord, chat: ChatState): boolean {
  let lastUser = -1;
  let at = -1;
  chat.entries.forEach((other, index) => {
    if (other.kind === "user") lastUser = index;
    else if (other.kind === "tool" && other.callId === entry.callId) at = index;
  });
  return at < 0 || at > lastUser;
}

/** Time a call has taken: its recorded duration, or what has passed since it started. */
export function entryElapsed(entry: ToolRecord, chat: ChatState, now: number): number | undefined {
  const call = chat.timing?.calls[entry.callId];
  if (!call) return undefined;
  if (call.durationMs !== undefined) return call.durationMs;
  // A call the run ended under never reports a time: it had run until the run ended.
  const ended = chat.timing?.runEndedAt;
  if (entry.outcome === undefined && chat.status === "terminated" && ended !== undefined && inCurrentRun(entry, chat)) {
    return Math.max(0, ended - call.startedAt);
  }
  if (entry.outcome !== undefined || chat.status !== "running" || !inCurrentRun(entry, chat)) return undefined;
  return Math.max(0, now - call.startedAt);
}

/** Time the run has taken, when this client saw it start. */
export function runElapsed(chat: ChatState, now: number): number | undefined {
  const started = chat.timing?.runStartedAt;
  if (started === undefined) return undefined;
  const ended = chat.timing?.runEndedAt;
  if (ended !== undefined) return Math.max(0, ended - started);
  return chat.status === "running" ? Math.max(0, now - started) : undefined;
}

// ---- Files ------------------------------------------------------------------

export type FileState = "read" | "changed" | "waiting";
export interface TouchedFile {
  path: string;
  state: FileState;
}

const READS = new Set(["read_file"]);
const CHANGES = new Set(["write_file", "edit_file", "notebook_edit", "undo_file"]);

/**
 * The files the run read or changed, from the `path` the file tools were given: first-seen
 * order, once each. A change counts when it succeeded; one waiting for an approval is
 * listed as waiting, and one that failed or was refused is not listed, because nothing
 * was done to the file.
 */
export function touchedFiles(chat: ChatState): TouchedFile[] {
  const files = new Map<string, FileState>();
  for (const entry of chat.entries) {
    if (entry.kind !== "tool") continue;
    const path = typeof entry.input?.path === "string" ? entry.input.path.trim() : "";
    if (!path) continue;
    const state = entryState(entry, chat);
    if (READS.has(entry.name) && state !== "failure" && state !== "denied") {
      if (!files.has(path)) files.set(path, "read");
    } else if (CHANGES.has(entry.name)) {
      if (state === "success") files.set(path, "changed");
      else if (state === "waiting") files.set(path, "waiting");
    }
  }
  return Array.from(files, ([path, state]) => ({ path, state }));
}
