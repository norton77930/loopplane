import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { readConversationNotes } from "../conversations";
import { useConversationNotes, useRunNotes } from "../hooks/useConversationNotes";
import type { RunState } from "../runState";

type Props = { id: string | null; state: RunState; enabled?: boolean; folder?: string | null };

function mount(initial: Props) {
  return renderHook(
    (props: Props) => {
      const notes = useConversationNotes();
      useRunNotes(notes, props.id, props.state, { enabled: props.enabled, folder: props.folder });
      return notes.notes;
    },
    { initialProps: initial },
  );
}

describe("useRunNotes", () => {
  beforeEach(() => localStorage.clear());

  it("stamps the time and folder while a run is going and keeps how it ended", () => {
    const { result, rerender } = mount({ id: "s1", state: "idle", folder: "loopplane" });
    expect(result.current).toEqual({});

    rerender({ id: "s1", state: "tool", folder: "loopplane" });
    expect(result.current.s1?.folder).toBe("loopplane");
    expect(result.current.s1?.at).toBeGreaterThan(0);
    expect(result.current.s1?.state).toBeUndefined();

    rerender({ id: "s1", state: "completed", folder: "loopplane" });
    expect(result.current.s1?.state).toBe("completed");
    expect(readConversationNotes().s1?.state).toBe("completed");
  });

  it("does not move a conversation's time when it is only opened", () => {
    localStorage.setItem("loopplane-conversation-notes", JSON.stringify({ s2: { at: 1000 } }));
    const { result, rerender } = mount({ id: null, state: "idle" });

    rerender({ id: "s2", state: "failed" });
    expect(result.current.s2).toEqual({ at: 1000, state: "failed" });
  });

  it("does not file the previous conversation's state under the one being opened", () => {
    const { result, rerender } = mount({ id: "s1", state: "completed" });
    rerender({ id: "s2", state: "completed", enabled: false });
    expect(result.current.s2).toBeUndefined();

    act(() => rerender({ id: "s2", state: "idle", enabled: true }));
    expect(result.current.s2).toBeUndefined();
  });

  it("keeps the notes in the storage it is given, and reads them from there", () => {
    sessionStorage.setItem("loopplane-conversation-notes", JSON.stringify({ s1: { at: 1000 } }));
    const { result } = renderHook(() => useConversationNotes(sessionStorage));

    expect(result.current.notes).toEqual({ s1: { at: 1000 } });
    act(() => result.current.note("s2", { state: "failed" }));
    act(() => result.current.forget("s1"));

    expect(readConversationNotes(sessionStorage)).toEqual({ s2: { state: "failed" } });
    expect(localStorage.length).toBe(0);
    sessionStorage.clear();
  });

  it("notes nothing for a conversation that has no id yet", () => {
    const { result } = mount({ id: null, state: "streaming" });
    expect(result.current).toEqual({});
  });
});
