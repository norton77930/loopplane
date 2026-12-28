/**
 * The conversation panel and its folder block (078 T045, redesign #73).
 *
 * Conversations are what a person opens the application to use, so they take the
 * column: a new-conversation button and a search box on top, then the list grouped
 * Today / Yesterday / Earlier, each row with its state mark, the folder it runs in,
 * its state word and its time. The folders sit in a block at the foot, with the
 * button that binds another one.
 *
 * `session.list` carries only id, title and starred, so the time, the state and the
 * folder come from the notes this device keeps about what it has seen
 * (`useConversationNotes`); a conversation never seen here has none and sits under
 * Earlier. Projects are not drawn: a conversation belongs to a folder, not to a
 * second grouping.
 *
 * Renderer-only draft note: unsent composer text is never listed here.
 */

import {
  CONVERSATION_GROUP_KEY,
  FolderMark,
  ListMark,
  StateMark,
  formatConversationTime,
  groupConversations,
  runStateKey,
  type ConversationNotes,
  type RunState,
} from "@loopplane/cowork-presentation";
import { useMemo, useState } from "react";

import { useTranslation } from "../i18n";
import { sessionDisplayTitle } from "../sessionTitle";
import { WorkspaceName, workspaceDisplayName } from "../workspaceName";

import type { SessionSummaryView, WorkspaceView } from "../sidecar";

/** Where the reading of a list stands: no answer yet, the last read failed, or read (#107). */
export type ListState = "loading" | "failed" | "read";

export type SessionSidebarProps = {
  sessions: SessionSummaryView[];
  workspaces: WorkspaceView[];
  /** An empty list says there is nothing only once it was read; hosts that omit these read first. */
  sessionsState?: ListState;
  workspacesState?: ListState;
  /** What this device last saw of each conversation: time, how its run ended, its folder. */
  notes?: ConversationNotes;
  activeSessionId?: string | null;
  /** The open conversation's state while it runs; the others show the state last noted. */
  activeRunState?: RunState;
  /**
   * The state of a conversation whose first message is on its way and that the runtime has not
   * named yet (#109). It is drawn as a row with nothing to press: there is no id to act on.
   */
  startingRunState?: RunState;
  selectedWorkspaceId?: string | null;
  busy?: boolean;
  onSelectSession: (sessionId: string) => void;
  onNewSession: () => void;
  onToggleStar: (sessionId: string, starred: boolean) => void;
  onDeleteSession: (sessionId: string) => void;
  onForkSession: (sessionId: string) => void;
  onBindWorkspace: () => void;
  onRelinkWorkspace: (workspaceId: string) => void;
  onSelectWorkspace: (workspaceId: string | null) => void;
  /** Takes the folder out of LoopPlane only; omitted hosts get no Remove button. */
  onRemove?: (workspaceId: string) => void;
  /** Footer action; omitted hosts simply get no button. */
  onOpenBackup?: () => void;
};

const AVAILABILITY_KEY: Record<string, string> = {
  available: "workspace.ready",
  relink_required: "workspace.moved",
  missing: "workspace.missing",
};

export function SessionSidebar({
  sessions,
  workspaces,
  sessionsState = "read",
  workspacesState = "read",
  notes = {},
  activeSessionId,
  activeRunState,
  startingRunState,
  selectedWorkspaceId,
  busy = false,
  onSelectSession,
  onNewSession,
  onToggleStar,
  onDeleteSession,
  onForkSession,
  onBindWorkspace,
  onRelinkWorkspace,
  onSelectWorkspace,
  onRemove,
  onOpenBackup,
}: SessionSidebarProps) {
  const { t, locale } = useTranslation();
  const availabilityLabel = (availability: string): string => {
    const key = AVAILABILITY_KEY[availability];
    // An unrecognized availability shows its own value rather than a guess.
    return key ? t(key) : availability;
  };
  const [query, setQuery] = useState("");
  const sessionTitle = (session: SessionSummaryView): string =>
    sessionDisplayTitle(session.title, t);

  const starting = startingRunState !== undefined;
  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const matching = needle
      ? sessions.filter((session) => sessionTitle(session).toLowerCase().includes(needle))
      : sessions;
    const listed: Array<{ session: SessionSummaryView | null; at: Date | null }> = matching.map((session) => {
      const at = notes[session.session_id]?.at;
      return { session, at: at === undefined ? null : new Date(at) };
    });
    if (starting && sessionDisplayTitle(null, t).toLowerCase().includes(needle)) {
      listed.unshift({ session: null, at: new Date() });
    }
    return groupConversations(listed);
    // The titles depend on the language too.
  }, [sessions, notes, starting, query, locale]);
  const none = groups.length === 0;
  // With nothing held from an earlier read, "none" and "no match" would both be a guess.
  const sessionsUnread = sessions.length === 0 && sessionsState !== "read";

  function renderStarting(state: RunState) {
    return (
      <li key="starting" className="conversation-row session-row">
        <div className="conversation-open" aria-current="true">
          <StateMark state={state} size="sm" />
          <span className="conversation-title">{sessionDisplayTitle(null, t)}</span>
          <span className="conversation-meta">
            <span className="conversation-state">{t(runStateKey(state))}</span>
          </span>
        </div>
      </li>
    );
  }

  function renderSession(session: SessionSummaryView, at: Date | null) {
    const title = sessionTitle(session);
    const isStarred = Boolean(session.starred);
    const active = activeSessionId === session.session_id;
    const note = notes[session.session_id];
    const state: RunState | undefined =
      active && activeRunState && activeRunState !== "idle" ? activeRunState : note?.state;
    const stateWord = state ? t(runStateKey(state)) : null;
    const time = formatConversationTime(at, locale);
    const folder = note?.folder ? workspaceDisplayName(note.folder, t).short : null;
    return (
      <li
        key={session.session_id}
        className="conversation-row session-row"
        data-keep-actions={isStarred ? "true" : undefined}
      >
        <button
          type="button"
          className="conversation-open"
          aria-current={active ? "true" : undefined}
          // Not `disabled`: the row just clicked is busy at once, and would lose the focus (#108).
          aria-disabled={busy ? "true" : undefined}
          onClick={() => {
            if (!busy) onSelectSession(session.session_id);
          }}
        >
          {state ? (
            <StateMark state={state} size="sm" />
          ) : (
            <span className="conversation-mark-empty" aria-hidden="true" />
          )}
          <span className="conversation-title">{title}</span>
          <span className="conversation-meta">
            {folder ? <span className="folder-label">{folder}</span> : null}
            {stateWord ? <span className="conversation-state">{stateWord}</span> : null}
            {time ? <span className="conversation-time">{time}</span> : null}
          </span>
        </button>
        {/* Row actions stay in the accessibility tree and reachable by keyboard;
            CSS only fades them until the row is hovered or focused, so three
            buttons per row stop competing with the titles. */}
        <span className="conversation-actions">
          <button
            type="button"
            aria-label={isStarred ? t("sidebar.unstar") : t("sidebar.star")}
            disabled={busy}
            onClick={() => onToggleStar(session.session_id, !isStarred)}
          >
            {isStarred ? "★" : "☆"}
          </button>
          <button
            type="button"
            aria-label={t("sidebar.fork")}
            disabled={busy}
            onClick={() => onForkSession(session.session_id)}
          >
            {t("sidebar.fork")}
          </button>
          <button
            type="button"
            aria-label={t("sidebar.delete")}
            disabled={busy}
            onClick={() => onDeleteSession(session.session_id)}
          >
            {t("sidebar.delete")}
          </button>
        </span>
      </li>
    );
  }

  return (
    <div className="conversation-nav session-sidebar">
      <div className="conversation-panel-top">
        <button
          type="button"
          className="primary panel-new sidebar-new-session"
          aria-label="LoopPlane smoke new session"
          disabled={busy}
          onClick={() => onNewSession()}
        >
          <span aria-hidden="true">+</span>
          <span>{t("sidebar.newSession")}</span>
        </button>
        <label className="panel-search">
          <ListMark size={14} />
          <input
            type="search"
            className="sidebar-search"
            aria-label={t("sidebar.searchLabel")}
            placeholder={t("sidebar.search")}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
      </div>

      {/* One list, so the fixed packaged-smoke locator resolves to exactly one
          element: the group headings are rows inside it, not separate lists. */}
      <ul
        className="conversation-list"
        aria-label="LoopPlane smoke session list"
        data-testid="session-list"
      >
        {groups.map((group) => [
          <li key={`${group.key}-title`} className="conversation-group-title" role="presentation">
            {t(CONVERSATION_GROUP_KEY[group.key])}
          </li>,
          ...group.items.map((item) =>
            item.session
              ? renderSession(item.session, item.at)
              : startingRunState && renderStarting(startingRunState),
          ),
        ])}
        {sessionsState === "failed" && (
          <li className="conversation-empty">
            <span role="status">{t("sidebar.sessionsUnread")}</span>
          </li>
        )}
        {none && !sessionsUnread && (
          <li className="conversation-empty">
            {query.trim() ? t("sidebar.noMatches") : t("sidebar.noSessions")}
          </li>
        )}
        {none && sessionsUnread && sessionsState === "loading" && (
          <li className="conversation-empty">
            <span role="status">{t("sidebar.loadingSessions")}</span>
          </li>
        )}
      </ul>

      <section className="folder-block" aria-labelledby="folder-block-title">
        <h3 className="folder-block-title" id="folder-block-title">
          {t("sidebar.folders")}
        </h3>
        <ul data-testid="workspace-list">
          {workspaces.map((workspace) => {
            const selected = selectedWorkspaceId === workspace.id;
            const missing = workspace.availability !== "available";
            return (
              <li
                key={workspace.id}
                className="folder-row"
                data-availability={workspace.availability}
              >
                <button
                  type="button"
                  className="folder-name"
                  aria-current={selected ? "true" : undefined}
                  disabled={busy}
                  onClick={() => onSelectWorkspace(workspace.id)}
                >
                  <FolderMark size={16} />
                  <span className="folder-name-text">
                    <WorkspaceName label={workspace.label} />
                  </span>
                </button>
                <span className="folder-status" data-missing={missing ? "true" : "false"}>
                  <span aria-hidden="true">{missing ? "✕" : "✓"}</span>{" "}
                  {availabilityLabel(workspace.availability)}
                </span>
                <span className="folder-actions">
                  {/* A folder that is missing offers Relink as well as Remove, as the banner does (#32). */}
                  {missing && (
                    <button
                      type="button"
                      className="folder-action"
                      disabled={busy}
                      onClick={() => onRelinkWorkspace(workspace.id)}
                    >
                      {t("sidebar.relink")}
                    </button>
                  )}
                  {onRemove && (
                    <button
                      type="button"
                      className="folder-action"
                      aria-label={t("sidebar.removeFolderLabel", {
                        name: workspaceDisplayName(workspace.label, t).full,
                      })}
                      disabled={busy}
                      onClick={() => onRemove(workspace.id)}
                    >
                      {t("sidebar.removeFolder")}
                    </button>
                  )}
                </span>
              </li>
            );
          })}
          {workspacesState === "failed" && (
            <li className="folder-empty">
              <span role="status">{t("sidebar.foldersUnread")}</span>
            </li>
          )}
          {workspaces.length === 0 && workspacesState === "read" && (
            <li className="folder-empty">{t("sidebar.noWorkspaces")}</li>
          )}
          {workspaces.length === 0 && workspacesState === "loading" && (
            <li className="folder-empty">
              <span role="status">{t("sidebar.loadingWorkspaces")}</span>
            </li>
          )}
        </ul>
        <button
          type="button"
          className="folder-bind"
          disabled={busy}
          onClick={() => onBindWorkspace()}
        >
          <span aria-hidden="true">+</span> {t("sidebar.bindFolder")}
        </button>
        {onOpenBackup && (
          <button type="button" className="folder-backup" onClick={onOpenBackup}>
            {t("sidebar.backup")}
          </button>
        )}
      </section>
    </div>
  );
}
