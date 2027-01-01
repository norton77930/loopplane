/**
 * @loopplane/cowork-presentation — first-party shared presentation surface (078).
 *
 * Transport-neutral exports for Web and Desktop adapters. US4 (T061+) moves
 * chat/shell/settings components here; US3 exports multi-pane shell primitives.
 */

/** Package identity for workspace resolution smoke checks. */
export const COWORK_PRESENTATION_PACKAGE = "@loopplane/cowork-presentation" as const;

/** Scaffold marker: non-empty public surface before component extraction. */
export const COWORK_PRESENTATION_SCAFFOLD = true as const;

export type {
  PaneDraft,
  PaneId,
  PaneMode,
  PaneState,
  PaneWorkspaceState,
} from "./panes/types";
export {
  assignPaneSession,
  canSubmitFromPane,
  claimLease,
  closePane,
  createEmptyWorkspace,
  focusPane,
  getFocusedPane,
  openPane,
  releaseLease,
  setPaneDraft,
} from "./panes/state";
export {
  COMPOSER_MAX_HEIGHT,
  growTextarea,
  resetTextareaHeight,
  shouldSubmitOnKey,
} from "./composer";
export {
  ASKS_FIRST_POSTURE,
  paneReadOnlyReason,
  paneStateLabel,
  permissionPostureLabel,
  terminationReasonLabel,
  toolConsequence,
} from "./vocabulary";
export {
  applyTheme,
  followSystemTheme,
  initTheme,
  persistTheme,
  resolveTheme,
  storedTheme,
  systemTheme,
  toggleTheme,
} from "./theme";
export type { StoredTheme, Theme } from "./theme";
export { useTheme } from "./hooks/useTheme";
export { CoworkShell } from "./components/CoworkShell";
export type { CoworkShellProps } from "./components/CoworkShell";
export { RuntimeUnavailable } from "./components/RuntimeUnavailable";
export type { RuntimeUnavailableProps } from "./components/RuntimeUnavailable";
export { AuditView } from "./components/AuditView";
export type { AuditEntry, AuditViewProps } from "./components/AuditView";
export { ApprovalDock } from "./components/ApprovalDock";
export type {
  ApprovalDecision,
  ApprovalDockProps,
} from "./components/ApprovalDock";
export { QuestionDock } from "./components/QuestionDock";
export type { QuestionDockProps } from "./components/QuestionDock";
export {
  dismissOnEscape,
  focusElement,
  prefersReducedMotion,
  REDUCED_MOTION_MEDIA,
  restoreFocus,
} from "./focus";
export type {
  CoworkPresentationHost,
  PresentationSubmitOptions,
  ProgressHandler,
} from "./host";
export {
  defaultCapabilityMap,
  isAllowlistedCapabilityAction,
} from "./host";
export type {
  PresentationAgentControls,
  PresentationAvailability,
  PresentationCapability,
  PresentationCapabilityId,
  PresentationCapabilityMap,
  PresentationInspection,
  PresentationSessionSummary,
} from "./models";
export { PRESENTATION_CAPABILITY_MAP } from "./models";
export {
  ZERO_USAGE,
  approvalDecided,
  errored,
  fileChangeGrantChanged,
  initialState,
  lastRunOpen,
  lastRunOver,
  questionAnswered,
  reduce,
  runSettled,
  streamOpened,
  userPrompt,
} from "./state/chat";
export type {
  ChatState,
  ConversationEntry,
  PastEnding,
  RawEvent,
  Reopened,
  RunSettlement,
  SentFile,
  TokenUsage,
  UsageState,
} from "./state/chat";
export { chatFromMessages, pastEndingOf, wasAlreadyRead } from "./state/storedMessages";
export type { StoredConversation, StoredItem } from "./state/storedMessages";
export { failureCauseOf, failureWords, type FailureCause } from "./failureCause";
export { recordedMessages, recordedPosition, shownPosition } from "./state/forking";
export type { RecordedMessage } from "./state/forking";
export { TranscriptNote, ReadOnlyStrip } from "./components/PastConversation";
export {
  ActivityMark,
  BrandMark,
  FolderMark,
  IconRail,
  ListMark,
  LogoutMark,
  PlusMark,
  SlidersMark,
} from "./components/IconRail";
export type { IconRailProps } from "./components/IconRail";
export { ActivityToggle, ShellFrame, useShowActivity } from "./components/ShellFrame";
export { ActivityColumn } from "./components/ActivityColumn";
export { endingOf } from "./components/RunEnding";
export type {
  ActivityColumnProps,
  DescribeToolRow,
  MessageListToolEntry,
  ToolRowContext,
  ToolRowDescription,
} from "./components/ActivityColumn";
export type { ShellFrameProps } from "./components/ShellFrame";
export { StateMark } from "./components/StateMark";
export { FOLD_QUERY, useConversationPanel } from "./hooks/useConversationPanel";
export { useConversationNotes, useRunNotes } from "./hooks/useConversationNotes";
export { useMediaQuery } from "./hooks/useMediaQuery";
export {
  CONVERSATION_GROUP_KEY,
  CONVERSATION_NOTES_KEY,
  conversationGroupOf,
  formatConversationTime,
  groupConversations,
  readConversationNotes,
  writeConversationNotes,
} from "./conversations";
export type {
  ConversationGroup,
  ConversationGroupKey,
  ConversationNote,
  ConversationNotes,
} from "./conversations";
export {
  ENDED_STATES,
  RUN_STATES,
  chatRunState,
  endedStateOf,
  isEndedState,
  runStateKey,
} from "./runState";
export type { RunState } from "./runState";
export { AppShell } from "./components/AppShell";
export type { AppShellProps } from "./components/AppShell";
export { MessageList } from "./components/MessageList";
export type {
  MessageListProps,
} from "./components/MessageList";
export { InspectionFoot } from "./components/InspectionFoot";
export type { InspectionFootItem, InspectionFootProps } from "./components/InspectionFoot";
export { inspectionFootItems } from "./inspectionFoot";
export type { InspectionFootCost, InspectionFootInput } from "./inspectionFoot";
export { InspectionPanel } from "./components/InspectionPanel";
export type {
  InspectionLoaders,
  InspectionMcpServer,
  InspectionMemoryEntry,
  InspectionSkill,
  InspectionTool,
} from "./components/InspectionPanel";
export { CapabilitySettingsView } from "./components/CapabilitySettingsView";
export type {
  CapabilitySettingsTab,
  CapabilitySettingsViewProps,
} from "./components/CapabilitySettingsView";
export { AgentControlsSettings } from "./components/settings/AgentControlsSettings";
export type {
  AgentControlsProjection,
  AgentControlsService,
  AgentControlsSettingsProps,
  SessionContextSummary,
  SessionCost,
  WorkspaceContext,
} from "./components/settings/AgentControlsSettings";
// 083 Wave 3: the six Web settings panels behind narrow service ports (FR-020),
// plus the modal primitives and settings helpers they render with. apps/web
// adapts its ApiClient to these ports and re-exports the moved primitives.
export { Modal } from "./components/Modal";
export { useFocusTrap } from "./hooks/useFocusTrap";
export type { FocusTrapOptions } from "./hooks/useFocusTrap";
export {
  CapabilityDetail,
} from "./components/settings/CapabilityDetail";
export type { CapabilityDetailField } from "./components/settings/CapabilityDetail";
export { EmptySection } from "./components/settings/EmptySection";
export { McpSettings } from "./components/settings/McpSettings";
export type {
  CapabilityActionResult,
  McpDetail,
  McpRecord,
  McpSettingsService,
} from "./components/settings/McpSettings";
export { MemorySettings } from "./components/settings/MemorySettings";
export type {
  MemoryDetail,
  MemoryRecord,
  MemorySettingsService,
} from "./components/settings/MemorySettings";
export { SkillSettings } from "./components/settings/SkillSettings";
export type {
  SkillDefinition,
  SkillDetail,
  SkillRecord,
  SkillSettingsService,
} from "./components/settings/SkillSettings";
export { ScheduleSettings } from "./components/settings/ScheduleSettings";
export type {
  ScheduleDetail,
  ScheduleRecord,
  ScheduleSettingsService,
} from "./components/settings/ScheduleSettings";
export { WorkspaceSettings } from "./components/settings/WorkspaceSettings";
export type {
  WorkspaceContextRecord,
  WorkspaceSettingsService,
} from "./components/settings/WorkspaceSettings";
export { ModelDefaultSettings } from "./components/settings/ModelDefaultSettings";
export type {
  ModelCatalogEntry,
  ModelDefaultSettingsService,
  ModelDefaultView,
} from "./components/settings/ModelDefaultSettings";
export { PresentationI18nProvider, statusLabel, useTranslation } from "./i18n/i18n";
export type { Translation, TranslationMessages } from "./i18n/i18n";
