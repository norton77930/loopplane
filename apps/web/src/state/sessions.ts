import type { SessionSummary } from "../api/types";

const PREFERRED_MODEL_KEY = "loopplane.preferredModel";

interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): unknown;
  removeItem(key: string): unknown;
}

function defaultStorage(): StorageLike | null {
  return typeof window === "undefined" ? null : window.localStorage;
}

export function loadPreferredModel(storage: StorageLike | null = defaultStorage()) {
  return storage?.getItem(PREFERRED_MODEL_KEY) ?? null;
}

export function savePreferredModel(
  model: string | null,
  storage: StorageLike | null = defaultStorage(),
) {
  if (!storage) return;
  if (model) storage.setItem(PREFERRED_MODEL_KEY, model);
  else storage.removeItem(PREFERRED_MODEL_KEY);
}

const TITLE_LIMIT = 40;

/** A sidebar title from a first message: one trimmed line, capped with an ellipsis. */
export function titleFromPrompt(prompt: string): string {
  const line = prompt.replace(/\s+/g, " ").trim();
  return line.length > TITLE_LIMIT ? `${line.slice(0, TITLE_LIMIT).trimEnd()}…` : line;
}

/** Most recently active first: the order in which a busy session is looked for. */
export function byRecentActivity(sessions: SessionSummary[]): SessionSummary[] {
  const time = (session: SessionSummary) =>
    Math.max(Date.parse(session.last_active_at) || 0, Date.parse(session.created_at) || 0);
  return [...sessions].sort((a, b) => time(b) - time(a));
}

export function chooseActiveAfterDelete(
  activeId: string | null,
  sessions: SessionSummary[],
  deletedIds: Set<string>,
): string | null {
  if (activeId && !deletedIds.has(activeId)) return activeId;
  return sessions.find((session) => !deletedIds.has(session.session_id))?.session_id ?? null;
}
