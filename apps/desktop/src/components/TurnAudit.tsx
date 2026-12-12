/**
 * The turn audit, worded for a reader (#62).
 *
 * The shared list prints the time exactly as the checkpoint stored it, an ISO timestamp with
 * fractional seconds and an offset. Here the time is the person's own, in the window's
 * language, and every part of the line is a word or a count.
 */

import type { AuditEntry } from "@loopplane/cowork-presentation";

import { useTranslation } from "../i18n";

/** The time as the person reads it; empty when the stored value is not a time. */
export function auditTime(recordedAt: string | null, locale: string): string {
  if (!recordedAt) return "";
  const at = new Date(recordedAt);
  if (Number.isNaN(at.getTime())) return "";
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(at);
}

export function TurnAudit({
  entries,
  loading = false,
  failed = false,
}: {
  entries: AuditEntry[];
  loading?: boolean;
  failed?: boolean;
}) {
  const { t, locale } = useTranslation();
  // A word for a value of a closed set; one this window has no word for is shown as it came.
  const word = (prefix: string, value: string) => {
    const key = `${prefix}.${value}`;
    const label = t(key);
    return label === key ? value : label;
  };
  const count = (key: string, n: number) => t(key).replace("{n}", String(n));

  if (loading) return <div role="status">{t("audit.loading")}</div>;
  if (failed) return <div role="alert">{t("audit.unavailable")}</div>;

  return (
    <section aria-label={t("audit.label")}>
      {entries.length === 0 ? (
        <p>{t("audit.empty")}</p>
      ) : (
        <ul>
          {entries.map((entry) => {
            const time = auditTime(entry.recorded_at, locale);
            return (
              <li key={entry.audit_id}>
                <span>{count("audit.turnOrdinal", entry.turn_ordinal)}</span>
                <span> · {word("audit.state", entry.state)}</span>
                {entry.termination_reason && <span> · {word("audit.reason", entry.termination_reason)}</span>}
                {entry.turns_taken !== null && (
                  <span>
                    {" "}
                    ·{" "}
                    {count(
                      entry.turns_taken === 1 ? "terminated.turn.one" : "terminated.turn.other",
                      entry.turns_taken,
                    )}
                  </span>
                )}
                <span> · {count("audit.checkpoint", entry.checkpoint_sequence)}</span>
                {time && <time dateTime={entry.recorded_at ?? undefined}> · {time}</time>}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
