/**
 * The current run's warnings (issue #46), between the activity column's head and its
 * scrolling body, so they stay in view while the timeline scrolls.
 *
 * A warning with a fixed meaning is said in this client's own words, so an internal id or a
 * line number never reaches the screen; one the client does not know is shown as written.
 */

import { useLayoutEffect, useRef, useState } from "react";

import { useTranslation } from "../i18n/i18n";
import type { ChatState, RunNotice } from "../state/chat";
import { blockedReason, endingOf } from "./RunEnding";

/** The notices the panel lists. A blocking rule's reason belongs to the ending, once there is one. */
function listed(chat: ChatState, endingCard: boolean): RunNotice[] {
  // Not while the run goes on, or while its ending is still inferred: the stream's own
  // ending may be about to show the reason on its card, and it must not flash here first.
  const ruleWaits = chat.status === "running" || endingOf(chat)?.source === "outcome";
  const onCard = endingCard && blockedReason(chat) !== undefined;
  return (chat.notices ?? []).filter((notice) => notice.kind !== "blocked" || !(ruleWaits || onCard));
}

export function RunNotices({ chat, endingCard }: { chat: ChatState; endingCard: boolean }) {
  const { t } = useTranslation();
  const notices = listed(chat, endingCard);
  const panel = useRef<HTMLElement>(null);
  const [scrolls, setScrolls] = useState(false);
  // A tall panel scrolls inside itself, and then has to be reachable by keyboard.
  useLayoutEffect(() => {
    const element = panel.current;
    if (!element) return undefined;
    const measure = () => setScrolls(element.scrollHeight > element.clientHeight);
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  });

  // The wrapper is always there: a live region announces only what is added to it.
  return (
    <div className="run-notices-region" aria-live="polite">
      {notices.length > 0 ? (
        <section ref={panel} className="run-notices" aria-label={t("notices.title")} tabIndex={scrolls ? 0 : undefined}>
          <h3>
            {t("notices.title")} <span>{notices.length}</span>
          </h3>
          <ul>
            {notices.map((notice) => (
              <li key={`${notice.kind}:${notice.message}`}>
                <strong>{t(`notices.${notice.kind}.title`)}</strong>
                <p>{notice.kind === "blocked" || notice.kind === "unknown" ? notice.message : t(`notices.${notice.kind}.detail`)}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
