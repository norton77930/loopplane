import { useTranslation } from "../i18n/i18n";

/** What stands in the transcript's place when there are no words to show. */
export function TranscriptNote({ kind, onRetry }: { kind: "failed" | "empty" | "not-stored"; onRetry?: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="messages">
      <div className="conversation-note" role={kind === "failed" ? "alert" : undefined}>
        <h2>{t(`past.${kind}`)}</h2>
        <p>{t(`past.${kind}.hint`)}</p>
        {onRetry ? <button type="button" className="primary" onClick={onRetry}>{t("past.retry")}</button> : null}
      </div>
    </div>
  );
}

/** What stands in the composer's place while a conversation can only be read. */
export function ReadOnlyStrip({ onNewChat }: { onNewChat: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="read-only-strip" role="note">
      <span>{t("past.readOnly")}</span>
      <button type="button" className="primary" onClick={onNewChat}>{t("past.newChat")}</button>
    </div>
  );
}
