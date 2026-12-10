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
  composerHidden?: boolean;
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
  composerHidden = false,
  chatStage,
  children,
}: AppShellProps) {
  return (
    <ShellFrame
      rail={rail}
      conversationPanel={sidebar}
      conversationPanelOpen={sidebarOpen}
      conversationPanelOverlay={sidebarOverlay}
      onDismissConversationPanel={onDismissSidebar}
      activity={panel}
      stage={chatStage}
    >
      {header}
      <ActivityToggle />
      {banner}
      <div className="chat-content">{children}</div>
      <div className="composer-slot" hidden={composerHidden}>
        {composer}
      </div>
    </ShellFrame>
  );
}
