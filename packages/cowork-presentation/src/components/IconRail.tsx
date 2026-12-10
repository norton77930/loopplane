import type { ReactNode, Ref, SVGProps } from "react";

import { useTranslation } from "../i18n/i18n";

function RailIcon({ children, ...props }: SVGProps<SVGSVGElement>) {
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...props}
    >
      {children}
    </svg>
  );
}

/** The product mark: a filled tile with the loop glyph cut out of it. */
export function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <svg
      className="brand-mark"
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <rect x="1.5" y="1.5" width="29" height="29" rx="8" fill="currentColor" />
      <path d="M9 21V11M9 21h14M13 17h6" stroke="var(--bg)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export const PlusMark = () => (
  <RailIcon>
    <path d="M10 4v12M4 10h12" />
  </RailIcon>
);
export const ListMark = ({ size = 20 }: { size?: number }) => (
  <RailIcon width={size} height={size}>
    <path d="M7.5 5h9M7.5 10h9M7.5 15h9M3.5 5h.01M3.5 10h.01M3.5 15h.01" />
  </RailIcon>
);
export const SlidersMark = () => (
  <RailIcon>
    <path d="M3.5 6h13M3.5 14h13" />
    <circle cx="7" cy="6" r="2" fill="var(--bg)" />
    <circle cx="13" cy="14" r="2" fill="var(--bg)" />
  </RailIcon>
);
export const LogoutMark = () => (
  <RailIcon>
    <path d="M8 4H4.5a1 1 0 00-1 1v10a1 1 0 001 1H8M12 7l3 3-3 3M15 10H8" />
  </RailIcon>
);
export const FolderMark = ({ size = 16 }: { size?: number }) => (
  <RailIcon width={size} height={size}>
    <path d="M2.5 5.5a1 1 0 011-1h4l1.5 1.8h7a1 1 0 011 1v7.2a1 1 0 01-1 1h-12a1 1 0 01-1-1z" />
  </RailIcon>
);
export const ActivityMark = () => (
  <RailIcon width="16" height="16">
    <path d="M2.5 10h3l2-5.5 4 11 2-5.5h4" />
  </RailIcon>
);

export interface IconRailProps {
  /** Starts a new conversation. */
  onNewConversation: () => void;
  /** The new-conversation button reads as current while the open conversation is a new one. */
  newConversationCurrent?: boolean;
  /** Shows or hides the conversation panel. */
  onToggleConversations: () => void;
  conversationsOpen: boolean;
  /** Id of the panel the list button controls. */
  conversationsControls?: string;
  onOpenSettings: () => void;
  settingsOpen?: boolean;
  settingsButtonRef?: Ref<HTMLButtonElement>;
  /** Web only: signs the person out. Left out, no button is drawn. */
  onLogout?: () => void;
  /** Overrides, for hosts with their own accessible names (the packaged smoke's fixed locators). */
  newConversationProps?: { "aria-label"?: string };
  /** Extra controls above log out and settings, such as language and theme. */
  children?: ReactNode;
}

/**
 * The narrow rail at the left edge: new conversation, the conversation list, then
 * log out (web) and settings at the foot. Buttons keep this order for the keyboard.
 */
export function IconRail({
  onNewConversation,
  newConversationCurrent = false,
  onToggleConversations,
  conversationsOpen,
  conversationsControls = "conversation-panel",
  onOpenSettings,
  settingsOpen = false,
  settingsButtonRef,
  onLogout,
  newConversationProps,
  children,
}: IconRailProps) {
  const { t } = useTranslation();
  const newLabel = t("rail.newConversation");
  const listLabel = t("rail.conversations");
  const settingsLabel = t("rail.settings");
  const logoutLabel = t("rail.logOut");
  return (
    <nav className="icon-rail" aria-label={t("rail.label")}>
      <div className="rail-brand">
        <BrandMark />
      </div>
      <button
        type="button"
        className="rail-button"
        title={newLabel}
        aria-label={newLabel}
        aria-current={newConversationCurrent ? "true" : undefined}
        {...newConversationProps}
        onClick={onNewConversation}
      >
        <PlusMark />
      </button>
      <button
        type="button"
        className="rail-button"
        title={listLabel}
        aria-label={listLabel}
        aria-expanded={conversationsOpen}
        aria-controls={conversationsControls}
        onClick={onToggleConversations}
      >
        <ListMark />
      </button>
      <div className="rail-grow" />
      {children ? <div className="rail-extras">{children}</div> : null}
      {onLogout ? (
        <button type="button" className="rail-button" title={logoutLabel} aria-label={logoutLabel} onClick={onLogout}>
          <LogoutMark />
        </button>
      ) : null}
      <button
        type="button"
        className="rail-button"
        title={settingsLabel}
        aria-label={settingsLabel}
        aria-pressed={settingsOpen}
        ref={settingsButtonRef}
        onClick={onOpenSettings}
      >
        <SlidersMark />
      </button>
    </nav>
  );
}
