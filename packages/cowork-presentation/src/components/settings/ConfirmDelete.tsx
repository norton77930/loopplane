import { useState, type ReactNode } from "react";

import { useTranslation } from "../../i18n/i18n";
import { Modal } from "../Modal";

interface Pending {
  title: string;
  name: string;
  onConfirm: () => void;
}

/**
 * The product's own confirmation for deleting in settings: themed, names what goes, Escape cancels,
 * focus starts on Cancel and is trapped (via Modal). Replaces the native `window.confirm`.
 */
export function useConfirmDelete(): {
  askToDelete: (request: Pending) => void;
  confirmDialog: ReactNode;
} {
  const { t } = useTranslation();
  const [pending, setPending] = useState<Pending | null>(null);

  const confirmDialog = pending ? (
    <Modal onClose={() => setPending(null)} label={pending.title}>
      <div className="dialog confirm-dialog">
        <h2 className="confirm-dialog-title">{pending.title}</h2>
        <p className="confirm-dialog-body">
          {t("confirm.deleteBody").replace("{name}", pending.name)}
        </p>
        <div className="dialog-actions">
          <button type="button" onClick={() => setPending(null)}>
            {t("common.cancel")}
          </button>
          <button
            type="button"
            className="danger-button"
            onClick={() => {
              const request = pending;
              setPending(null);
              request.onConfirm();
            }}
          >
            {t("settings.action.delete")}
          </button>
        </div>
      </div>
    </Modal>
  ) : null;

  return { askToDelete: setPending, confirmDialog };
}
