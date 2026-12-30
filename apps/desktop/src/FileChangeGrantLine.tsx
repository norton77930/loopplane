/**
 * The line under the message box while file changes go through without asking (ADR 0031 D7),
 * with the button that takes that back (D6). Drawn only while the runtime says it is on.
 */

import { useTranslation } from "./i18n";

export function FileChangeGrantLine({
  folder,
  pending,
  failed,
  onAskAgain,
}: {
  /** The folder's name, when there is one to say. */
  folder?: string;
  /** The take-back is waiting for the runtime's word. */
  pending: boolean;
  /** The last take-back did not go through: the grant is still on. */
  failed: boolean;
  onAskAgain: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="file-grant-line" role="status" data-testid="file-grant-line">
      <span>
        <b>{t("fileGrant.title")}</b> · {folder ? t("fileGrant.scope", { folder }) : t("fileGrant.scopeNoFolder")}
      </span>
      <button type="button" disabled={pending} onClick={onAskAgain}>
        {t("fileGrant.askAgain")}
      </button>
      {failed ? <span className="file-grant-problem">{t("fileGrant.failed")}</span> : null}
    </div>
  );
}
