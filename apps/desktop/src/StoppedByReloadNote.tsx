/**
 * Why a conversation ends where it does after the window was reloaded, and how to go on (#180).
 * Drawn at the end of its transcript until the next message is sent there.
 */

import type { StoppedByReload } from "./global";
import { useTranslation } from "./i18n";

const LINE_KEYS = {
  "file-change": "reloadStop.fileChange",
  action: "reloadStop.action",
} as const;

export function StoppedByReloadNote({ waiting }: Pick<StoppedByReload, "waiting">) {
  const { t } = useTranslation();
  return (
    <div className="stopped-by-reload" role="status" data-testid="stopped-by-reload">
      <b>{t("reloadStop.title")}</b>
      <span>{t(waiting === null ? "reloadStop.nothingWaiting" : LINE_KEYS[waiting])}</span>
    </div>
  );
}
