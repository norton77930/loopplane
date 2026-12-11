import { useEffect, useRef, useState } from "react";

import { focusElement, restoreFocus } from "../focus";

export interface DockFocusOptions<T extends HTMLElement> {
  /** Where to send focus on return, when the host knows a better place than where it was. */
  returnFocus?: HTMLElement | null;
  /** Where to send it when that place is gone. */
  fallbackFocus?: HTMLElement | null;
  /** The control that takes focus when the block appears. Absent or null: the block itself. */
  firstFocus?: (block: T) => HTMLElement | null | undefined;
}

/**
 * Focus for a block docked in the page rather than opened over it (an approval or a question
 * waiting for the person). It does not hold focus in: the rest of the page stays reachable.
 *
 * When the block appears, focus moves into it and the place it left is remembered. When the
 * block is answered the host calls `giveBack`; when the host takes the block away instead (a
 * stopped run) and focus has fallen to the page, that happens by itself. A person who has
 * moved focus elsewhere in the meantime is left where they are.
 */
export function useDockFocus<T extends HTMLElement>({ returnFocus, fallbackFocus, firstFocus }: DockFocusOptions<T>) {
  const ref = useRef<T>(null);
  const previous = useRef<HTMLElement | null>(null);
  const moved = useRef(false);
  const latest = useRef({ returnFocus, fallbackFocus });
  latest.current = { returnFocus, fallbackFocus };

  const column = useRef<Element | null>(null);

  function giveBack() {
    // Nothing to go back to (the composer is off while a run goes, so focus was on the page
    // when the block came): stay in the activity column, at its first tool entry.
    const inColumn = column.current?.querySelector<HTMLElement>(".timeline-entry button");
    restoreFocus(latest.current.returnFocus ?? previous.current, latest.current.fallbackFocus ?? inColumn);
  }
  const giveBackRef = useRef(giveBack);
  giveBackRef.current = giveBack;

  useEffect(() => {
    const block = ref.current;
    // Strict mode runs this effect twice; the first run is the one that saw the old place.
    if (!moved.current && block) {
      moved.current = true;
      const active = document.activeElement;
      previous.current = active instanceof HTMLElement && active !== document.body ? active : null;
      column.current = block.closest(".activity-body");
      focusElement(firstFocus?.(block) ?? block);
    }
    return () => {
      const active = document.activeElement;
      if (!active || active === document.body) giveBackRef.current();
    };
    // Only the focus at the moment the block appears matters; a later prop change must not steal it.
  }, []);

  return { ref, giveBack };
}

/**
 * Text for a polite live region that is already on the page when the text arrives. A region
 * that appears with its text already in it is announced unreliably; one whose text changes is not.
 */
export function useAnnouncement(text: string): string {
  const [said, setSaid] = useState("");
  useEffect(() => {
    setSaid(text);
  }, [text]);
  return said;
}
