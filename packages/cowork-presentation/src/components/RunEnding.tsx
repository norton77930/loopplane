/**
 * How a run ended, written once as the last entry of the activity column's timeline (issue #71):
 * the kind of ending in words, its cause, and the next step as a button.
 *
 * The words come from the ending's kind, never from the runtime's own reason: an internal
 * name or an unknown reason reaches the screen as the plain failed ending, not as itself.
 */

import { runElapsed } from "../activity";
import { endedStateOf, runStateKey, type RunState } from "../runState";
import { useTranslation } from "../i18n/i18n";
import type { ChatState, ConversationEntry } from "../state/chat";
import { StateMark } from "./StateMark";

type Terminated = Extract<ConversationEntry, { kind: "terminated" }>;

export interface RunEndingProps {
  chat: ChatState;
  /** Send the last message again; offered on a failed run. */
  onRetry?: () => void;
  /** False holds the Retry button while no message can be sent. */
  canRetry?: boolean;
  /** Take the person to the composer to carry on; offered on a run that hit a limit. */
  onFollowUp?: () => void;
  /** Open the settings that hold the provider's key; the first action when the provider refused it. */
  onOpenProviderSettings?: () => void;
}

/** The ending of the run just shown, or nothing while a run is going or before the first one. */
export function endingOf(chat: ChatState): Terminated | undefined {
  if (chat.status !== "terminated") return undefined;
  const last = [...chat.entries].reverse().find((entry) => entry.kind === "terminated");
  return last?.kind === "terminated" ? last : undefined;
}

/** The blocking rule's reason, when the ending card is where it is said. */
export function blockedReason(chat: ChatState): string | undefined {
  const ending = endingOf(chat);
  if (ending?.cause !== "prompt-blocked" || ending.byUser) return undefined;
  return chat.notices?.find((notice) => notice.kind === "blocked")?.message;
}

function causeKey(kind: RunState, ending: Terminated): string | undefined {
  // A known cause says more than the general text of its kind; the person's own Stop keeps its own.
  if (ending.cause && !ending.byUser) return `runEnding.cause.${ending.cause}`;
  switch (kind) {
    case "stopped":
      return ending.byUser ? "runEnding.stopped.byUser" : "runEnding.stopped.other";
    case "failed":
      return "runEnding.failed";
    case "limited":
      return ending.reason === "budget-exceeded" ? "runEnding.limited.budget" : "runEnding.limited.turns";
    default:
      return undefined;
  }
}

/** 41 s, or 6:12 once it passes a minute (the same clock as the column's head). */
function took(ms: number, t: (key: string) => string): string {
  const total = Math.floor(ms / 1000);
  if (total < 60) return `${total} ${t("activity.unit.s")}`;
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

export function RunEnding({ chat, onRetry, canRetry, onFollowUp, onOpenProviderSettings }: RunEndingProps) {
  const { t } = useTranslation();
  const ending = endingOf(chat);
  if (!ending) return null;
  const kind = endedStateOf(ending.reason, ending.byUser, ending.cause);
  const cause = causeKey(kind, ending);
  const turns =
    ending.turns === undefined
      ? null
      : t(ending.turns === 1 ? "terminated.turn.one" : "terminated.turn.other").replace("{n}", String(ending.turns));
  // A run that finished or was stopped says how long it took; one that failed or hit a limit says why.
  const elapsed = kind === "completed" || kind === "stopped" ? runElapsed(chat, Date.now()) : undefined;
  const duration = elapsed !== undefined && elapsed >= 1000 ? took(elapsed, t) : null;
  const line = [t(runStateKey(kind)), turns, duration].filter(Boolean).join(" · ");
  const reason = blockedReason(chat);
  const action = kind === "failed" ? onRetry : kind === "limited" ? onFollowUp : undefined;
  // Sending again with a refused key fails again, so the key comes first and Retry second.
  const openSettings = kind === "failed" && ending.cause === "auth-rejected" ? onOpenProviderSettings : undefined;

  return (
    <li className="timeline-entry run-ending" data-state={kind} data-testid="run-ending">
      <StateMark state={kind} />
      <div className="run-ending-card">
        <div className="run-ending-line">{line}</div>
        {cause ? <p className="run-ending-cause">{t(cause)}</p> : null}
        {/* Replaced by a function, so a "$" in the host's words stays as written. */}
        {reason !== undefined ? <p className="run-ending-cause">{t("runEnding.reason").replace("{reason}", () => reason)}</p> : null}
        {openSettings || action ? (
          <div className="run-ending-actions">
            {openSettings ? (
              <button type="button" className="run-ending-action primary" onClick={openSettings}>
                {t("runEnding.openProviderSettings")}
              </button>
            ) : null}
            {action ? (
              <button
                type="button"
                className={["run-ending-action", openSettings ? "" : kind === "failed" ? "primary" : "warn"].filter(Boolean).join(" ")}
                disabled={kind === "failed" && canRetry === false}
                onClick={action}
              >
                {t(kind === "failed" ? "terminated.failed.retry" : "runEnding.followUp")}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  );
}
