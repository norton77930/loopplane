import { createContext, useContext, useId, useState, type ReactNode } from "react";

import { useFocusTrap } from "../hooks/useFocusTrap";
import { useTranslation } from "../i18n/i18n";
import { runStateKey } from "../runState";
import { ActivityMark } from "./IconRail";
import { StateMark } from "./StateMark";

interface FrameContext {
  activityOpen: boolean;
  activityId: string;
  toggleActivity: () => void;
  hasActivity: boolean;
  /** Something waits for the person: an approval or a question. */
  attention: boolean;
}

const FrameContext = createContext<FrameContext | null>(null);

/**
 * Open the activity column and move focus into it, wherever it sits: a link from the
 * conversation to the work behind it. Absent a frame, or a column, it does nothing.
 */
export function useShowActivity(): (() => void) | null {
  const frame = useContext(FrameContext);
  if (!frame || !frame.hasActivity) return null;
  return () => {
    if (!frame.activityOpen) frame.toggleActivity();
    // The column folds in below the fold width, so it may not be drawn until after this render.
    setTimeout(() => document.getElementById(frame.activityId)?.focus(), 0);
  };
}

/**
 * The button that opens and closes the activity column where it has been folded away
 * (a narrow window). Where the column sits beside the conversation it is not drawn.
 * Place it in the conversation column, above the transcript.
 */
export function ActivityToggle() {
  const { t } = useTranslation();
  const frame = useContext(FrameContext);
  if (!frame || !frame.hasActivity) return null;
  return (
    <button
      type="button"
      className="activity-toggle"
      aria-expanded={frame.activityOpen}
      aria-controls={frame.activityId}
      onClick={frame.toggleActivity}
    >
      <ActivityMark />
      <span>{t("activity.label")}</span>
      {frame.attention ? (
        <span className="activity-toggle-flag">
          <StateMark state="approval" size="sm" />
          {t(runStateKey("approval"))}
        </span>
      ) : null}
    </button>
  );
}

export interface ShellFrameProps {
  /** The icon rail. */
  rail: ReactNode;
  /** What the conversation panel holds. */
  conversationPanel: ReactNode;
  conversationPanelOpen: boolean;
  /** The panel opens over the conversation (a narrow window): it traps focus and closes on Escape. */
  conversationPanelOverlay?: boolean;
  onDismissConversationPanel?: () => void;
  /** Id the rail's list button points at. */
  conversationPanelId?: string;
  /** The activity column's content; left out where the screen has none (settings). */
  activity?: ReactNode;
  /**
   * Something waits for the person (an approval or a question). Where the column is folded
   * away it opens when this turns true, so the block can take focus and be answered.
   */
  attention?: boolean;
  /**
   * What waits for the person, drawn above the conversation where the screen has no activity
   * column (settings) and the block would otherwise be out of sight.
   */
  waiting?: ReactNode;
  /** Marks an empty conversation so its stage can centre. */
  stage?: "empty" | "thread";
  testId?: string;
  /** The conversation column. */
  children: ReactNode;
}

/**
 * The four-track frame both apps share: rail, conversation panel (when open),
 * conversation and activity column. Below the fold width the activity column
 * leaves the grid and opens as a row under the conversation, so it takes room
 * from the transcript instead of covering it.
 */
export function ShellFrame({
  rail,
  conversationPanel,
  conversationPanelOpen,
  conversationPanelOverlay = false,
  onDismissConversationPanel,
  conversationPanelId = "conversation-panel",
  activity,
  attention = false,
  waiting,
  stage,
  testId,
  children,
}: ShellFrameProps) {
  const { t } = useTranslation();
  const activityId = useId();
  const [activityOpen, setActivityOpen] = useState(attention);
  const modal = conversationPanelOverlay && conversationPanelOpen;
  const panelRef = useFocusTrap<HTMLElement>(onDismissConversationPanel ?? (() => undefined), modal);
  const hasActivity = Boolean(activity);
  // Adjusting state when a prop changes: opening in the same render the block appears in lets it
  // take focus at once, where an effect would open the column after the block had tried.
  const [wasWaiting, setWasWaiting] = useState(attention);
  if (attention !== wasWaiting) {
    setWasWaiting(attention);
    if (attention) setActivityOpen(true);
  }

  return (
    <FrameContext.Provider
      value={{ activityOpen, activityId, toggleActivity: () => setActivityOpen((open) => !open), hasActivity, attention }}
    >
      <div
        className="shell"
        data-panel-open={conversationPanelOpen}
        data-panel-overlay={conversationPanelOverlay}
        data-has-activity={hasActivity}
        data-activity-open={activityOpen}
        data-attention={attention}
        data-chat-stage={stage}
        data-testid={testId}
      >
        {rail}
        {modal ? (
          <button
            type="button"
            className="panel-backdrop"
            aria-label={t("navigation.close")}
            onClick={onDismissConversationPanel}
          />
        ) : null}
        <aside
          id={conversationPanelId}
          className="conversation-panel"
          aria-label={t("navigation.label")}
          aria-modal={modal ? "true" : undefined}
          role={modal ? "dialog" : undefined}
          tabIndex={modal ? -1 : undefined}
          hidden={!conversationPanelOpen}
          ref={panelRef}
        >
          {conversationPanel}
        </aside>
        <section className="chat-column">
          {!activity && waiting ? <div className="waiting-slot">{waiting}</div> : null}
          {children}
        </section>
        {activity ? (
          <aside id={activityId} className="activity-column" aria-label={t("activity.label")} tabIndex={-1}>
            {activity}
          </aside>
        ) : null}
      </div>
    </FrameContext.Provider>
  );
}
