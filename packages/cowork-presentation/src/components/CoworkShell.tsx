/**
 * Multi-pane cowork shell (078 T053).
 *
 * Presentation-only: parent supplies pane state and action callbacks.
 */

import { useRef, type KeyboardEvent, type ReactNode } from "react";

export const PACKAGED_SMOKE_SUCCESS_MARKER = "loopplane-packaged-smoke-ok";

import { focusElement } from "../focus";
import { useTranslation } from "../i18n/i18n";
import { getFocusedPane } from "../panes/state";
import type { PaneWorkspaceState } from "../panes/types";
import { paneStateLabel } from "../vocabulary";
import { ActivityToggle, ShellFrame } from "./ShellFrame";

export type CoworkShellProps = {
  workspace: PaneWorkspaceState;
  /** The icon rail. */
  rail?: ReactNode;
  /** The conversation panel's content. */
  leftSidebar?: ReactNode;
  leftSidebarOpen?: boolean;
  /** The panel opens over the conversation (a narrow window). */
  leftSidebarOverlay?: boolean;
  onDismissLeftSidebar?: () => void;
  /** The activity column's content; the column folds into a toggle in a narrow window. */
  rightSidebar?: ReactNode;
  /** Something waits for the person: a folded column opens when this turns true. */
  attention?: boolean;
  /** What waits for the person, shown where the screen has no activity column (`bare`). */
  waiting?: ReactNode;
  /**
   * A full-width screen that is not a conversation (settings): the rail stays, but the
   * conversation panel, the pane tabs and the activity column are left out.
   */
  bare?: boolean;
  children: ReactNode;
  onFocusPane: (paneId: string) => void;
  onClosePane: (paneId: string) => void;
  onRequestInteractive: (paneId: string) => void;
  /** When true, closing lease owner requires confirmation. */
  ownerCloseNeedsConfirm?: boolean;
  onConfirmOwnerClose?: (paneId: string) => void;
};

export function CoworkShell({
  workspace,
  rail,
  leftSidebar,
  leftSidebarOpen = true,
  leftSidebarOverlay = false,
  onDismissLeftSidebar,
  rightSidebar,
  attention,
  waiting,
  bare = false,
  children,
  onFocusPane,
  onClosePane,
  onRequestInteractive,
  ownerCloseNeedsConfirm = true,
  onConfirmOwnerClose,
}: CoworkShellProps) {
  const { t } = useTranslation();
  const focused = getFocusedPane(workspace);
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const paneIds = workspace.order.filter((paneId) =>
    workspace.panes.some((pane) => pane.paneId === paneId),
  );

  function onPaneKeyDown(event: KeyboardEvent<HTMLButtonElement>, paneId: string) {
    const currentIndex = paneIds.indexOf(paneId);
    if (currentIndex === -1) return;

    let nextIndex: number | undefined;
    switch (event.key) {
      case "ArrowRight":
        nextIndex = (currentIndex + 1) % paneIds.length;
        break;
      case "ArrowLeft":
        nextIndex = (currentIndex - 1 + paneIds.length) % paneIds.length;
        break;
      case "Home":
        nextIndex = 0;
        break;
      case "End":
        nextIndex = paneIds.length - 1;
        break;
      default:
        return;
    }

    event.preventDefault();
    const nextPaneId = paneIds[nextIndex];
    onFocusPane(nextPaneId);
    focusElement(tabRefs.current[nextPaneId]);
  }

  return (
    <ShellFrame
      rail={rail}
      conversationPanel={leftSidebar}
      conversationPanelOpen={leftSidebarOpen && !bare}
      conversationPanelOverlay={leftSidebarOverlay}
      onDismissConversationPanel={onDismissLeftSidebar}
      activity={bare ? undefined : rightSidebar}
      attention={attention}
      waiting={bare ? waiting : undefined}
      testId="cowork-shell"
    >
      <div className="cowork-center">
        <div className="pane-tabs" role="tablist" aria-label={t("shell.openSessions")} hidden={bare}>
          {workspace.order.map((paneId) => {
            const pane = workspace.panes.find((p) => p.paneId === paneId);
            if (!pane) return null;
            const selected = workspace.focusedPaneId === paneId;
            return (
              <div key={paneId} className="pane-tab" role="presentation">
                <button
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  data-mode={pane.mode}
                  data-lease-owner={pane.leaseOwner ? "true" : "false"}
                  className={selected ? "selected" : undefined}
                  tabIndex={selected ? 0 : -1}
                  ref={(element) => {
                    tabRefs.current[paneId] = element;
                  }}
                  // The state was carried by a "● " prefix and a
                  // " (read-only)" suffix inside the label, which put it in the
                  // accessible name by accident and made it a footnote visually.
                  // It is now an indicator with an explicit name, so a screen
                  // reader hears the same sentence the sidebar shows.
                  aria-label={`${pane.title} — ${t(
                    paneStateLabel(pane.mode, pane.leaseOwner),
                  )}`}
                  onClick={() => onFocusPane(paneId)}
                  onKeyDown={(event) => onPaneKeyDown(event, paneId)}
                >
                  <span className="pane-tab-indicator" aria-hidden="true" />
                  <span className="pane-tab-title">{pane.title}</span>
                </button>
                <button
                  type="button"
                  aria-label={t("shell.closePane").replace("{title}", pane.title)}
                  onClick={() => {
                    if (
                      pane.leaseOwner &&
                      ownerCloseNeedsConfirm &&
                      onConfirmOwnerClose
                    ) {
                      onConfirmOwnerClose(paneId);
                      return;
                    }
                    onClosePane(paneId);
                  }}
                >
                  ×
                </button>
              </div>
            );
          })}
        </div>
        <ActivityToggle />
        {!bare && focused && focused.mode === "read_only" && (
          <div className="pane-banner" role="status">
            {t("pane.readOnlyBanner")}
            {workspace.leaseOwnerPaneId &&
              workspace.leaseOwnerPaneId !== focused.paneId && (
                <> {t("pane.otherRunning")}</>
              )}{" "}
            <button
              type="button"
              onClick={() => onRequestInteractive(focused.paneId)}
            >
              {t("pane.takeOver")}
            </button>
          </div>
        )}
        <div
          className="pane-body"
          data-pane-id={focused?.paneId ?? ""}
          aria-label="LoopPlane smoke latest outcome"
          role="group"
        >
          {children}
        </div>
      </div>
    </ShellFrame>
  );
}
