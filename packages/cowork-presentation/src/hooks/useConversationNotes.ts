import { useCallback, useEffect, useRef, useState } from "react";

import {
  readConversationNotes,
  writeConversationNotes,
  type ConversationNote,
  type ConversationNotes,
} from "../conversations";
import { isEndedState, type RunState } from "../runState";

/**
 * The notes about conversations, and a way to add to them. They are kept in `storage`, which has
 * to be the same object on every render; without one it is `localStorage`.
 */
export function useConversationNotes(storage?: Pick<Storage, "getItem" | "setItem">): {
  notes: ConversationNotes;
  note: (id: string, patch: ConversationNote | ((previous: ConversationNote) => ConversationNote)) => void;
  forget: (id: string) => void;
} {
  const [notes, setNotes] = useState<ConversationNotes>(() => readConversationNotes(storage));

  const note = useCallback<ReturnType<typeof useConversationNotes>["note"]>((id, patch) => {
    setNotes((current) => {
      const previous = current[id] ?? {};
      const next = { ...previous, ...(typeof patch === "function" ? patch(previous) : patch) };
      const all = { ...current, [id]: next };
      writeConversationNotes(all, storage);
      return all;
    });
  }, [storage]);

  const forget = useCallback((id: string) => {
    setNotes((current) => {
      if (!(id in current)) return current;
      const { [id]: _gone, ...rest } = current;
      writeConversationNotes(rest, storage);
      return rest;
    });
  }, [storage]);

  return { notes, note, forget };
}

/**
 * Remember what the open conversation's run does, so the list can show it for the
 * conversations that are not open.
 *
 * A run in progress stamps the time (and the folder it runs in); the state it ends in is kept.
 * Opening an old conversation records how it ended but does not move its time. Turn `enabled`
 * off while a conversation's history is loading: the state is then still the previous
 * conversation's.
 */
export function useRunNotes(
  notes: Pick<ReturnType<typeof useConversationNotes>, "note">,
  conversationId: string | null | undefined,
  state: RunState,
  options: { enabled?: boolean; folder?: string | null } = {},
): void {
  const { enabled = true, folder } = options;
  const { note } = notes;
  const previous = useRef<{ id: string; state: RunState } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    if (!conversationId) {
      previous.current = null;
      return;
    }
    const before = previous.current?.id === conversationId ? previous.current.state : undefined;
    previous.current = { id: conversationId, state };
    const live = (value: RunState) => value !== "idle" && !isEndedState(value);
    if (live(state)) {
      note(conversationId, { at: Date.now(), ...(folder ? { folder } : {}) });
    } else if (isEndedState(state)) {
      note(
        conversationId,
        before !== undefined && live(before) ? { state, at: Date.now() } : { state },
      );
    }
  }, [conversationId, state, enabled, folder, note]);
}
