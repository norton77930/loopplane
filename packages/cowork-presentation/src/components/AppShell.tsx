import type { ReactNode } from "react";

import { ActivityToggle, ShellFrame } from "./ShellFrame";

export interface AppShellProps {
  /** The icon rail. */
  rail: ReactNode;
  /** The conversation panel's content: new conversation, search and the list. */
  sidebar: ReactNode;
  sidebarOpen?: boolean;
  /** The panel opens over the conversation (a narrow window). */
  sidebarOverlay?: boolean;
  onDismissSidebar?: () => void;
  header: ReactNode;
  banner?: ReactNode;
  composer: ReactNode;
  /** The activity column's content; the column folds into a toggle in a narrow window. */
  panel?: ReactNode;
  /** Something waits for the person: a folded column opens when this turns true. */
  attention?: boolean;
  /** What waits for the person, shown where the screen has no activity column (`bare`). */
  waiting?: ReactNode;
  composerHidden?: boolean;
  /**
   * A full-width screen that is not a conversation (settings): the rail stays, but the
   * conversation panel, the header, banner and activity column are left out.
   */
  bare?: boolean;
  /** `empty` centers the conversation stage; omitted leaves the existing column. */
  chatStage?: "empty" | "thread";
  children: ReactNode;
}

/** Transport-neutral shell: hosts application-supplied controls and presentation state only. */
export function AppShell({
  rail,
  sidebar,
  sidebarOpen = true,
  sidebarOverlay = false,
  onDismissSidebar,
  header,
  banner,
  composer,
  panel,
  attention,
  waiting,
  composerHidden = false,
  bare = false,
  chatStage,
  children,
}: AppShellProps) {
  return (
    <ShellFrame
      rail={rail}
      conversationPanel={sidebar}
      conversationPanelOpen={sidebarOpen && !bare}
      conversationPanelOverlay={sidebarOverlay}
      onDismissConversationPanel={onDismissSidebar}
      activity={bare ? undefined : panel}
      attention={attention}
      waiting={bare ? waiting : undefined}
      stage={chatStage}
    >
      {bare ? null : header}
      <ActivityToggle />
      {bare ? null : banner}
      <div className="chat-content">{children}</div>
      <div className="composer-slot" hidden={composerHidden}>
        {composer}
      </div>
    </ShellFrame>
  );
}
