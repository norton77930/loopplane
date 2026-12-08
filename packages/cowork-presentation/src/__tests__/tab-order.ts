import { fireEvent } from "@testing-library/react";

/**
 * jsdom does not move focus on Tab. This stands in for the browser: it sends the keydown and,
 * when nothing called preventDefault, moves focus to the next (or previous) tab stop of the
 * whole document the way a browser would, a radio group being one stop. A trap that fails to
 * hold focus therefore shows up as focus landing outside the dialog.
 */
const TABBABLE =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

type Stop = { members: HTMLElement[]; forward: HTMLElement; backward: HTMLElement };

function stops(): Stop[] {
  const result: Stop[] = [];
  const seen = new Set<HTMLElement>();
  for (const element of Array.from(document.querySelectorAll<HTMLElement>(TABBABLE))) {
    if (seen.has(element)) continue;
    if (element instanceof HTMLInputElement && element.type === "radio" && element.name) {
      const members = Array.from(
        document.querySelectorAll<HTMLInputElement>(`input[type="radio"][name="${element.name}"]:not([disabled])`),
      );
      members.forEach((member) => seen.add(member));
      const checked = members.find((member) => member.checked);
      result.push({ members, forward: checked ?? members[0]!, backward: checked ?? members[members.length - 1]! });
    } else {
      seen.add(element);
      result.push({ members: [element], forward: element, backward: element });
    }
  }
  return result;
}

export function pressTab(shift = false): void {
  const active = document.activeElement as HTMLElement;
  const proceed = fireEvent.keyDown(active, { key: "Tab", shiftKey: shift });
  if (!proceed) return;
  const all = stops();
  const index = all.findIndex((stop) => stop.members.includes(active));
  const next = shift
    ? index <= 0
      ? all[all.length - 1]
      : all[index - 1]
    : index === -1 || index === all.length - 1
      ? all[0]
      : all[index + 1];
  (shift ? next?.backward : next?.forward)?.focus();
}
