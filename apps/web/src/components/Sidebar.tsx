import { useEffect, useId, useLayoutEffect, useRef, useState, type MutableRefObject } from "react";
import { createPortal } from "react-dom";

import {
  CONVERSATION_GROUP_KEY,
  ListMark,
  StateMark,
  formatConversationTime,
  groupConversations,
  runStateKey,
  type RunState,
} from "@loopplane/cowork-presentation";

import type { SessionSummary } from "../api/types";
import { useTranslation } from "../i18n/i18n";
import { titleOf } from "../state/sessions";
import { Modal } from "./Modal";
import { Skeleton } from "./Skeleton";
import { BranchIcon, MoreHorizontalIcon, PlusIcon, StarIcon } from "./icons/Icons";

// The conversation panel (FR-008; 030; #73): new conversation and search on top, then the
// conversations by a human title (label, with a short-id fallback): the starred ones first, then
// Today / Yesterday / Earlier, each with its state mark, state word and time, and its actions.
interface Props {
  sessions: SessionSummary[];
  activeId: string | null;
  onOpen: (id: string) => void;
  onNew: () => void;
  onRename?: (id: string, title: string) => void;
  onDelete?: (id: string) => void;
  onToggleStar?: (id: string, next: boolean) => void;
  onSearch?: (query: string) => void;
  onBulkDelete?: (ids: string[]) => void;
  loading?: boolean;
  /** How the conversation last looked here (its run state); unknown conversations show none. */
  stateOf?: (session: SessionSummary) => RunState | undefined;
}

/** What the delete dialog is asking about: one named conversation, or several. */
type PendingDelete =
  | { kind: "one"; id: string; title: string }
  /** `title` is set when exactly one conversation is selected, so the dialog can name it. */
  | { kind: "many"; ids: string[]; title?: string };

export function Sidebar({
  sessions,
  activeId,
  onOpen,
  onNew,
  onRename,
  onDelete,
  onToggleStar,
  onSearch,
  onBulkDelete,
  loading,
  stateOf,
}: Props) {
  const { t } = useTranslation();
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  // Starred conversations are found without knowing their day, so they are listed once, on top.
  // Each group keeps the order the host lists them in: newest first.
  const starred = sessions.filter((session) => session.starred);
  const groups = [
    ...(starred.length > 0 ? [{ key: "starred", title: "sidebar.starred", sessions: starred }] : []),
    ...groupConversations(
      sessions.filter((session) => !session.starred).map((session) => ({ session, at: new Date(session.last_active_at) })),
    ).map((group) => ({ key: group.key, title: CONVERSATION_GROUP_KEY[group.key], sessions: group.items.map((item) => item.session) })),
  ];
  const navRef = useRef<HTMLElement>(null);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete | null>(null);
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const searching = query.trim() !== "";
  // Where focus goes when the dialog closes: the control that opened it.
  const returnFocusRef = useRef<HTMLElement | null>(null);
  // The host replaces the list with the matches while searching, which can leave the open
  // conversation out. Its row, as last listed, is then shown on its own above the matches.
  const lastCurrent = useRef<SessionSummary | null>(null);
  const listedCurrent = sessions.find((session) => session.session_id === activeId);
  if (listedCurrent) lastCurrent.current = listedCurrent;
  const pinnedCurrent =
    searching && activeId && !listedCurrent && lastCurrent.current?.session_id === activeId
      ? lastCurrent.current
      : null;
  const currentLabelId = useId();
  // The conversation whose star had the focus when its row was taken down. Starring moves a row
  // to another group, which builds it anew: the new star takes the focus back.
  const starFocus = useRef<string | null>(null);
  // Runs after the rows' own effects: what none of them claimed is forgotten, so a row that
  // comes back later takes no focus.
  useLayoutEffect(() => {
    starFocus.current = null;
  });

  useEffect(() => {
    if (pendingDelete !== null || !returnFocusRef.current) return;
    const target = returnFocusRef.current;
    returnFocusRef.current = null;
    // The opener can be gone (its row was just deleted); the new-chat button is the next stop.
    (target.isConnected ? target : navRef.current?.querySelector<HTMLElement>(".new-chat"))?.focus();
  }, [pendingDelete]);

  function askToDelete(request: PendingDelete, opener: HTMLElement | null) {
    returnFocusRef.current = opener;
    setPendingDelete(request);
  }

  function confirmDelete() {
    const request = pendingDelete;
    setPendingDelete(null);
    if (!request) return;
    if (request.kind === "one") {
      onDelete?.(request.id);
    } else {
      onBulkDelete?.(request.ids);
      setSelectedIds(new Set());
    }
  }

  function toggleSelected(id: string, selected: boolean) {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (selected) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  function bulkDelete(event: { currentTarget: HTMLElement }) {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    const only = ids.length === 1 ? sessions.find((session) => session.session_id === ids[0]) : undefined;
    askToDelete(
      { kind: "many", ids, ...(only ? { title: titleOf(only) } : {}) },
      event.currentTarget,
    );
  }

  function clearSearch() {
    setQuery("");
    onSearch?.("");
    searchRef.current?.focus();
  }

  function renderRow(session: SessionSummary) {
    return (
      <SessionRow
        key={session.session_id}
        session={session}
        state={stateOf?.(session)}
        active={session.session_id === activeId}
        onOpen={onOpen}
        onRename={onRename}
        canDelete={Boolean(onDelete)}
        onAskDelete={askToDelete}
        onToggleStar={onToggleStar}
        starFocus={starFocus}
        selectable={Boolean(onBulkDelete)}
        selected={selectedIds.has(session.session_id)}
        onSelect={toggleSelected}
      />
    );
  }

  const newChatLabel = t("sidebar.newChat").replace(/^\+\s*/, "");

  return (
    <nav className="conversation-nav" aria-label={t("sidebar.navLabel")} ref={navRef}>
      <div className="conversation-panel-top">
        <button type="button" className="new-chat panel-new" aria-label={newChatLabel} onClick={onNew}>
          <PlusIcon width={16} height={16} />
          <span>{newChatLabel}</span>
        </button>
        {onSearch && (
          <label className="panel-search">
            <ListMark size={14} />
            <input
              ref={searchRef}
              className="session-search"
              aria-label={t("sidebar.searchLabel")}
              type="search"
              placeholder={t("sidebar.search")}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                onSearch(event.target.value);
              }}
            />
          </label>
        )}
      </div>
      {onSearch && (
        // Always mounted so a screen reader hears the count change; the open conversation may be
        // absent from the matches, and this line says why.
        <div className="session-search-status" data-testid="search-status" aria-live="polite">
          {searching ? (
            <>
              <span>
                {t(sessions.length === 1 ? "sidebar.results.one" : "sidebar.results.other").replace(
                  "{n}",
                  String(sessions.length),
                )}
              </span>
              <button type="button" className="session-search-clear" onClick={clearSearch}>
                {t("sidebar.clearSearch")}
              </button>
            </>
          ) : null}
        </div>
      )}
        {pinnedCurrent ? (
          // Not one of the matches, so not counted in "N results".
          <div className="conversation-group session-current" role="group" aria-labelledby={currentLabelId}>
            <h3 className="conversation-group-title" id={currentLabelId}>
              {t("sidebar.currentConversation")}
            </h3>
            <ul>{renderRow(pinnedCurrent)}</ul>
          </div>
        ) : null}
      <div className="conversation-list" data-testid="sessions">
        {loading && sessions.length === 0 ? (
          <Skeleton rows={4} />
        ) : sessions.length === 0 ? (
          // While searching, "0 results" above already says it; "No conversations yet" would be untrue.
          searching ? null : <div className="conversation-empty sidebar-empty">{t("sidebar.empty")}</div>
        ) : (
          groups.map((group) => (
            <div key={group.key} className="conversation-group">
              <h3 className="conversation-group-title">{t(group.title)}</h3>
              <ul>{group.sessions.map(renderRow)}</ul>
            </div>
          ))
        )}
      </div>
      {/* After the list, so showing it never moves the rows above; it sticks to the bottom of a long list. */}
      {onBulkDelete && selectedIds.size > 0 && (
        <div className="bulk-delete-bar">
          <button type="button" className="bulk-delete" onClick={bulkDelete}>
            {t("sidebar.deleteSelectedCount").replace("{n}", String(selectedIds.size))}
          </button>
        </div>
      )}
      {/* Portalled out of the panel: it may be an overlay with its own stacking, which would trap and clip a fixed backdrop. */}
      {pendingDelete
        ? createPortal(
            <DeleteDialog
              request={pendingDelete}
              onCancel={() => setPendingDelete(null)}
              onConfirm={confirmDelete}
            />,
            document.body,
          )
        : null}
    </nav>
  );
}

/** The product's own confirmation for deleting: themed, names what goes, Escape cancels. */
function DeleteDialog({
  request,
  onCancel,
  onConfirm,
}: {
  request: PendingDelete;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = useTranslation();
  const named = request.title;
  const title =
    named !== undefined
      ? t("sidebar.deleteConfirm")
      : t("sidebar.deleteManyTitle").replace("{n}", String(request.kind === "many" ? request.ids.length : 1));
  const body = named !== undefined ? t("sidebar.deleteBody").replace("{title}", named) : t("sidebar.deleteManyBody");
  return (
    <Modal onClose={onCancel} label={title}>
      <div className="dialog confirm-dialog">
        <h2 className="confirm-dialog-title">{title}</h2>
        <p className="confirm-dialog-body">{body}</p>
        <div className="dialog-actions">
          <button type="button" onClick={onCancel}>
            {t("common.cancel")}
          </button>
          <button type="button" className="danger-button" onClick={onConfirm}>
            {t("sidebar.delete")}
          </button>
        </div>
      </div>
    </Modal>
  );
}

/**
 * Select the whole title with the caret at its start. A plain select() leaves the caret at
 * the end, which scrolls a long title so that only its tail shows.
 */
function selectTitleFromStart(input: HTMLInputElement | null) {
  if (!input) return;
  input.setSelectionRange(0, input.value.length, "backward");
  input.scrollLeft = 0;
}

interface RowProps {
  session: SessionSummary;
  state?: RunState;
  active: boolean;
  onOpen: (id: string) => void;
  onRename?: (id: string, title: string) => void;
  canDelete?: boolean;
  onAskDelete?: (request: PendingDelete, opener: HTMLElement | null) => void;
  onToggleStar?: (id: string, next: boolean) => void;
  starFocus: MutableRefObject<string | null>;
  selectable?: boolean;
  selected?: boolean;
  onSelect?: (id: string, selected: boolean) => void;
}

function SessionRow({
  session,
  state,
  active,
  onOpen,
  onRename,
  canDelete,
  onAskDelete,
  onToggleStar,
  starFocus,
  selectable,
  selected,
  onSelect,
}: RowProps) {
  const { t, locale } = useTranslation();
  const [menuOpen, setMenuOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState("");
  const title = titleOf(session);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const starRef = useRef<HTMLButtonElement>(null);
  // How tall the row was when renaming began: the one-line input keeps the rows below in place.
  const [heightBeforeRename, setHeightBeforeRename] = useState(0);

  useLayoutEffect(() => {
    if (starFocus.current === session.session_id) starRef.current?.focus();
    // Runs while a row that is going away is still in the document, with its focus.
    return () => {
      if (starRef.current && document.activeElement === starRef.current) starFocus.current = session.session_id;
    };
  }, []);

  // Enter saves; Escape or blur (click away) cancels.
  function save() {
    const value = draft.trim();
    if (value) onRename?.(session.session_id, value);
    setRenaming(false);
  }

  const stateWord = state ? t(runStateKey(state)) : null;
  const branchWord = session.forked_from_session_id ? t("sidebar.branch") : null;
  const time = formatConversationTime(new Date(session.last_active_at), locale);

  return (
    <li
      className="conversation-row session-item"
      data-keep-actions={selected || session.starred ? "true" : undefined}
      data-renaming={renaming || undefined}
      style={renaming && heightBeforeRename ? { minHeight: heightBeforeRename } : undefined}
    >
      {/* While renaming, the actions step aside so the input has the row's whole width.
          The input takes the title button's place in the row. It must be a new element there, so
          that autoFocus (applied only on mount) puts the focus — and Escape — on it. */}
      {renaming ? (
        <input
          className="session-rename"
          aria-label={t("sidebar.renameLabel")}
          aria-current={active}
          autoFocus
          ref={selectTitleFromStart}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") save();
            else if (event.key === "Escape") setRenaming(false);
          }}
          onBlur={() => setRenaming(false)}
        />
      ) : (
        <button
          type="button"
          className="session-open conversation-open"
          aria-current={active}
          aria-label={[title, stateWord, branchWord].filter(Boolean).join(" — ")}
          onClick={() => onOpen(session.session_id)}
        >
          {state ? <StateMark state={state} size="sm" /> : <span className="conversation-mark-empty" aria-hidden="true" />}
          <span className="conversation-title">{title}</span>
          <span className="conversation-meta">
            {stateWord ? <span className="conversation-state">{stateWord}</span> : null}
            {time ? <span className="conversation-time">{time}</span> : null}
            {branchWord ? (
              <span className="conversation-branch" title={branchWord}>
                <BranchIcon width={12} height={12} />
                <span>{branchWord}</span>
              </span>
            ) : null}
          </span>
        </button>
      )}
      {(selectable || (!renaming && (onToggleStar || onRename || canDelete))) && (
        <div className="conversation-actions">
          {selectable && (
            // The label is the box's hit area, larger than the box itself.
            <label className="session-select">
              <input
                type="checkbox"
                aria-label={t("sidebar.selectLabel").replace("{title}", title)}
                checked={Boolean(selected)}
                onChange={(event) => onSelect?.(session.session_id, event.target.checked)}
              />
            </label>
          )}
          {!renaming && onToggleStar && (
            <button
              type="button"
              ref={starRef}
              className="session-star"
              data-starred={session.starred ? "true" : "false"}
              aria-label={t(session.starred ? "sidebar.unstarLabel" : "sidebar.starLabel").replace("{title}", title)}
              onClick={() => onToggleStar(session.session_id, !session.starred)}
            >
              <StarIcon fill={session.starred ? "currentColor" : "none"} />
            </button>
          )}
          {!renaming && (onRename || canDelete) && (
        <div className="session-menu">
          <button
            type="button"
            ref={menuButtonRef}
            aria-label={t("sidebar.menuLabel")}
            onClick={() => setMenuOpen((open) => !open)}
          >
            <MoreHorizontalIcon />
          </button>
          {menuOpen && (
            <ul className="menu-popup" role="menu">
              {onRename && (
                <li>
                  <button
                    type="button"
                    onClick={() => {
                      setHeightBeforeRename(menuButtonRef.current?.closest("li")?.getBoundingClientRect().height ?? 0);
                      setDraft(session.label ?? "");
                      setRenaming(true);
                      setMenuOpen(false);
                    }}
                  >
                    {t("sidebar.rename")}
                  </button>
                </li>
              )}
              {canDelete && (
                <li>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onAskDelete?.(
                        { kind: "one", id: session.session_id, title },
                        menuButtonRef.current,
                      );
                    }}
                  >
                    {t("sidebar.delete")}
                  </button>
                </li>
              )}
            </ul>
          )}
        </div>
          )}
        </div>
      )}
    </li>
  );
}
