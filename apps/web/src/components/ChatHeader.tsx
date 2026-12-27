import type { Ref } from "react";

import { useTranslation } from "../i18n/i18n";
import type { ChatState, UsageState } from "../state/chat";
import { UsageIndicator } from "./UsageIndicator";
import { BranchIcon, PanelRightIcon } from "./icons/Icons";

// Conversation status for the open chat. Account controls live in the sidebar footer.
const LABEL_KEY: Record<ChatState["status"], string> = {
  idle: "header.idle",
  running: "header.running",
  terminated: "header.terminated",
  error: "header.error",
};

interface Props {
  /** `null` while the conversation is only read: it has no state to announce. */
  status: ChatState["status"] | null;
  usage: UsageState;
  cost?: string | null;
  sinceReopened?: boolean;
  inspectOpen: boolean;
  onToggleInspect: () => void;
  contextName?: string | null;
  modelName?: string | null;
  /** The open conversation's name; a new one says so. */
  title?: string;
  /** Set for a branch: the conversation it was forked from, whose name is null once it is deleted. */
  branchOf?: BranchOrigin;
  inspectButtonRef?: Ref<HTMLButtonElement>;
}

interface BranchOrigin {
  name: string | null;
  onOpen: () => void;
}

function BranchLine({ name, onOpen }: BranchOrigin) {
  const { t } = useTranslation();
  const [before, after] = t("header.branchOf").split("{name}");
  return (
    <div className="branch-line">
      <BranchIcon width={13} height={13} />
      {name === null ? (
        <span>{t("header.branchOfDeleted")}</span>
      ) : (
        <span>
          <span>{before}</span>
          <button type="button" title={name} aria-label={t("header.toOrigin").replace("{name}", () => name)} onClick={onOpen}>
            {name}
          </button>
          <span>{after}</span>
        </span>
      )}
    </div>
  );
}

export function ChatHeader({
  status,
  usage,
  cost,
  sinceReopened,
  inspectOpen,
  onToggleInspect,
  contextName,
  modelName,
  title,
  branchOf,
  inspectButtonRef,
}: Props) {
  const { t } = useTranslation();
  return (
    <header className="chat-header">
      <div className="chat-header-lines">
        <div className="chat-header-main">
          <div className="chat-header-name">
            <h1 className="chat-title">{title ?? t("rail.newConversation")}</h1>
            <span
              className="status"
              data-status={status ?? undefined}
              role="status"
              aria-live="polite"
              aria-atomic="true"
            >
              {status ? (
                <>
                  <span className="dot" aria-hidden="true" />
                  {t(LABEL_KEY[status])}
                </>
              ) : null}
            </span>
            {contextName && (
              <span className="session-context">{t("header.context")}: {contextName}</span>
            )}
          </div>
          {modelName && <span className="active-model">{t("composer.activeModel")}: {modelName}</span>}
          <UsageIndicator usage={usage} cost={cost} sinceReopened={sinceReopened} />
        </div>
        {branchOf ? <BranchLine {...branchOf} /> : null}
      </div>
      <div className="chat-header-actions">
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
