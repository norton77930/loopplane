// What the page says about an earlier conversation that takes messages again (ADR 0029 D2/D4).

import type { Reopened } from "@loopplane/cowork-presentation";

import type { SessionNoticeKind } from "./components/SessionNotice";
import type { ReopenRefusal } from "./presentation-host";

/** `afterConflict`: another conversation was just ended for this one, so that is not offered again. */
export function noticeOfRefusal(refusal: ReopenRefusal, afterConflict: boolean): SessionNoticeKind {
  return refusal === "conflict" && afterConflict ? "busy" : refusal;
}

/**
 * The line over the message it was opened again for. `model` is the id that answers now, null for
 * the server's own default; `shown` is the one the page showed until then, null when it knew none.
 * `start`: the message starts a branch, so there is a line only for a model that changed.
 */
export function openedAgain(
  at: number,
  model: string | null,
  shown: string | null,
  nameOf: (id: string) => string,
  start = false,
): Reopened | undefined {
  if (start && (shown === null || shown === model)) return undefined;
  return {
    at,
    model: model === null ? null : nameOf(model),
    ...(shown !== null && shown !== model ? { before: nameOf(shown) } : {}),
    ...(start ? { start } : {}),
  };
}
