import type { Ref } from "react";

import { useTranslation } from "../i18n/i18n";
import type { ChatState, UsageState } from "../state/chat";
import { UsageIndicator } from "./UsageIndicator";
import { PanelRightIcon } from "./icons/Icons";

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
  modelName?: string | null;
  /** The open conversation's name; a new one says so. */
  title?: string;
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
  modelName,
  title,
  inspectButtonRef,
}: Props) {
  const { t } = useTranslation();
  return (
    <header className="chat-header">
      <div className="chat-header-main">
        <h1 className="chat-title">{title ?? t("rail.newConversation")}</h1>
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
