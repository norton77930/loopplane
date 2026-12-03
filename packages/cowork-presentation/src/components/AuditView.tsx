import { useTranslation } from "../i18n/i18n";

export type AuditEntry = {
  audit_id: string;
  session_id: string;
  turn_ordinal: number;
  checkpoint_sequence: number;
  recorded_at: string | null;
  state: "completed" | "interrupted";
  termination_reason: string | null;
  turns_taken: number | null;
};

export type AuditViewProps = {
  entries: AuditEntry[];
  loading?: boolean;
  failed?: boolean;
};

export function AuditView({ entries, loading = false, failed = false }: AuditViewProps) {
  const { t } = useTranslation();
  const word = (prefix: string, value: string) => {
    const key = `${prefix}.${value}`;
    const label = t(key);
    return label === key ? value : label;
  };
  const count = (key: string, n: number) => t(key).replace("{n}", String(n));

  if (loading) {
    return <div role="status">{t("audit.loading")}</div>;
  }

  if (failed) {
    return <div role="alert">{t("audit.unavailable")}</div>;
  }

  return (
    <section aria-label={t("audit.label")}>
      {entries.length === 0 ? (
        <p>{t("audit.empty")}</p>
      ) : (
        <ul>
          {entries.map((entry) => (
            <li key={entry.audit_id}>
              <span>{word("audit.state", entry.state)}</span>
              {entry.termination_reason && (
                <span> · {word("audit.reason", entry.termination_reason)}</span>
              )}
              {entry.turns_taken !== null && (
                <span>
                  {" "}· {count(entry.turns_taken === 1 ? "terminated.turn.one" : "terminated.turn.other", entry.turns_taken)}
                </span>
              )}
              <span>
                {" "}· {count("audit.turnOrdinal", entry.turn_ordinal)} · {count("audit.checkpoint", entry.checkpoint_sequence)}
              </span>
              {entry.recorded_at && <time dateTime={entry.recorded_at}> · {entry.recorded_at}</time>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
