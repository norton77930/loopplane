import type { Ref } from "react";

import { useTranslation } from "../i18n/i18n";
import type { ChatState, UsageState } from "../state/chat";
import { UsageIndicator } from "./UsageIndicator";
import { MenuIcon, PanelRightIcon } from "./icons/Icons";

// Conversation status for the open chat. Account controls live in the sidebar footer.
const LABEL_KEY: Record<ChatState["status"], string> = {
  idle: "header.idle",
  running: "header.running",
  terminated: "header.terminated",
  error: "header.error",
};

interface Props {
  status: ChatState["status"];
  usage: UsageState;
  cost?: string | null;
  onStop: () => void;
  inspectOpen: boolean;
  onToggleInspect: () => void;
  contextName?: string | null;
  onToggleNavigation?: () => void;
  modelName?: string | null;
  navigationOpen?: boolean;
  inspectButtonRef?: Ref<HTMLButtonElement>;
}

export function ChatHeader({
  status,
  usage,
  cost,
  onStop,
  inspectOpen,
  onToggleInspect,
  contextName,
  onToggleNavigation,
  modelName,
  navigationOpen = false,
  inspectButtonRef,
}: Props) {
  const { t } = useTranslation();
  return (
    <header className="chat-header">
      {onToggleNavigation && (
        <button
          type="button"
          className="navigation-toggle"
          aria-label={t(navigationOpen ? "navigation.close" : "navigation.open")}
          aria-controls="session-navigation"
          aria-expanded={navigationOpen}
          onClick={onToggleNavigation}
        >
          <MenuIcon />
        </button>
      )}
      <div className="chat-header-main">
        <span className="brand">LoopPlane</span>
        <span
          className="status"
          data-status={status}
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
          <span className="dot" aria-hidden="true" />
          {t(LABEL_KEY[status])}
        </span>
        {modelName && <span className="active-model">Active model: {modelName}</span>}
        <UsageIndicator usage={usage} cost={cost} />
        {contextName && (
          <span className="session-context">Context: {contextName}</span>
        )}
      </div>
      <div className="chat-header-actions">
        {status === "running" && (
          <button type="button" className="danger" onClick={onStop}>
            {t("header.stop")}
          </button>
        )}
        <button
          type="button"
          ref={inspectButtonRef}
          className={inspectOpen ? "active" : ""}
          aria-pressed={inspectOpen}
          onClick={onToggleInspect}
        >
          <PanelRightIcon />
          <span className="action-label">{t("header.inspect")}</span>
        </button>
      </div>
    </header>
  );
}
