import { useEffect, useRef } from "react";

// Trap keyboard focus within a dialog (unit 032, FR-001/002): focus the first focusable on
// mount, cycle Tab/Shift+Tab within, call onClose on Escape, and restore focus to the previously
// focused element on unmount. A small in-house hook — no a11y dependency.
// Moved from apps/web in 083 Wave 3; apps/web re-exports it unchanged.
// 096: a caller that keeps its own Escape handling and its own first focus passes
// `handleEscape: false` and `moveFocusOnOpen: false`; the hook then only wraps Tab / Shift+Tab.
const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface FocusTrapOptions {
  /** Call `onClose` on Escape. Default true. */
  handleEscape?: boolean;
  /** Focus the first focusable control when the trap turns on. Default true. */
  moveFocusOnOpen?: boolean;
}

/**
 * A browser visits a radio group once, not once per button, so the group is one stop in the
 * cycle. Without this a group of radios at the edge lets Tab walk out of the dialog.
 */
interface Stop {
  members: HTMLElement[];
  forward: HTMLElement;
  backward: HTMLElement;
}

function tabStops(node: HTMLElement | null): Stop[] {
  if (!node) return [];
  const stops: Stop[] = [];
  const seen = new Set<HTMLElement>();
  for (const element of Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE))) {
    if (seen.has(element)) continue;
    if (element instanceof HTMLInputElement && element.type === "radio" && element.name) {
      const members = Array.from(
        node.querySelectorAll<HTMLInputElement>('input[type="radio"]:not([disabled])'),
      ).filter((radio) => radio.name === element.name && radio.form === element.form);
      members.forEach((member) => seen.add(member));
      const checked = members.find((member) => member.checked);
      stops.push({
        members,
        forward: checked ?? members[0],
        backward: checked ?? members[members.length - 1],
      });
    } else {
      seen.add(element);
      stops.push({ members: [element], forward: element, backward: element });
    }
  }
  return stops;
}

export function useFocusTrap<T extends HTMLElement>(
  onClose: () => void,
  enabled = true,
  restoreFocusOnCleanup = true,
  options: FocusTrapOptions = {},
) {
  const { handleEscape = true, moveFocusOnOpen = true } = options;
  const ref = useRef<T>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!enabled) return;
    const previous = document.activeElement as HTMLElement | null;
    const node = ref.current;
    const items = () =>
      node ? Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE)) : [];
    if (moveFocusOnOpen) (items()[0] ?? node)?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        if (!handleEscape) return;
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const stops = tabStops(node);
      if (stops.length === 0) return;
      const first = stops[0];
      const last = stops[stops.length - 1];
      const active = document.activeElement as HTMLElement | null;
      if (event.shiftKey && active && first.members.includes(active)) {
        event.preventDefault();
        last.backward.focus();
      } else if (!event.shiftKey && active && last.members.includes(active)) {
        event.preventDefault();
        first.forward.focus();
      }
    }

    node?.addEventListener("keydown", onKeyDown);
    return () => {
      node?.removeEventListener("keydown", onKeyDown);
      if (restoreFocusOnCleanup) previous?.focus?.();
    };
  }, [enabled, restoreFocusOnCleanup, handleEscape, moveFocusOnOpen]);

  return ref;
}
