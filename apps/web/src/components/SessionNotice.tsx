import { useTranslation } from "../i18n/i18n";
import type { ForkRefusal, ReopenRefusal } from "../presentation-host";

// Session states that are not a lost connection (web UI fixes F1/F4), so they never say
// "Disconnected" and never offer a Retry that cannot work:
// - conflict: opening a session answered 409; the action ends the user's other session and sends.
// - ending: the conversation's own earlier run has not ended yet; no action, a few seconds help.
// - busy: nothing of the user's could be ended, or the slot is still taken; no action.
// - ended: the conversation cannot be opened (again); the action starts a new chat with the draft.
// - fork…: no branch was made; no action, the conversation is as it was.
export type SessionNoticeKind = ReopenRefusal | ForkRefusal;

const ACTION_KEY: Partial<Record<SessionNoticeKind, string>> = {
  conflict: "notice.endAndSend",
  ended: "notice.newChat",
};

export function SessionNotice({
  kind,
  onAction,
}: {
  kind: SessionNoticeKind;
  onAction?: () => void;
}) {
  const { t } = useTranslation();
  const neutral = kind === "ended";
  const actionKey = ACTION_KEY[kind];
  return (
    <div
      className="error-banner session-notice"
      data-tone={neutral ? "neutral" : "alert"}
      role={neutral ? "note" : "alert"}
    >
      <span>{t(`notice.${kind}`)}</span>
      {actionKey && onAction ? (
        <button type="button" className="retry" onClick={onAction}>
          {t(actionKey)}
        </button>
      ) : null}
    </div>
  );
}
