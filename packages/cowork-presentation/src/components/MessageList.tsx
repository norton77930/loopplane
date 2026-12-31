import { Fragment, isValidElement, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ComponentPropsWithoutRef, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

import { runsOf } from "../activity";
import { formatMessageTime, formatReopenedAt } from "../conversations";
import { FOLD_QUERY } from "../hooks/useConversationPanel";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { useTranslation } from "../i18n/i18n";
import { remarkCjkEmphasis } from "../markdown/cjkEmphasis";
import { settledMarkdown } from "../markdown/streamingTable";
import { isTimed, type ConversationEntry, type PastEnding, type Reopened, type SentFile } from "../state/chat";
import { forkable } from "../state/forking";
import { useShowActivity } from "./ShellFrame";
import { StateGlyph } from "./StateMark";

const BOTTOM_THRESHOLD = 40;
/** The room left above what the person asked, while the view is held there. */
const ASKED_GAP = 8;

/** How far the view is from the end of the transcript. */
const gapBelow = (element: HTMLElement) => element.scrollHeight - element.scrollTop - element.clientHeight;

export interface MessageListProps {
  entries: ConversationEntry[];
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  /** Send the last message again. Offered at the end of a conversation read from its record, when its last run failed. */
  onRetryFailed?: () => void;
  /** Fork at the entry with this index. It is offered on the messages of every run that is over. */
  onFork?: (index: number) => void;
  /** In a branch: the entry that starts the first run which was not copied into it. */
  newFrom?: number;
  loading?: boolean;
  /** The conversation takes no more messages: an empty one is not greeted. */
  ended?: boolean;
  /** The one line of what to do next in a new conversation. Absent, the shared line is used. */
  emptyHint?: string;
  /** What else a new conversation needs said, drawn under that line (the desktop's no-folder notice). */
  emptyNotice?: ReactNode;
  /** The reply is still being written: a caret follows the end of its text. */
  streaming?: boolean;
  /** The call an approval is waiting on: the line for its run of calls says so. */
  waitingCall?: string;
  /**
   * The request an approval or a question is waiting on. In a narrow window, where the waiting
   * block takes much of the height, the view goes to what the person asked, once per request.
   */
  waitingFor?: string;
  /** Said after the last message, as part of the transcript; following the end keeps it in view. */
  endNote?: ReactNode;
}

export function MessageList({
  entries,
  onRegenerate,
  canRegenerate,
  onRetryFailed,
  onFork,
  newFrom,
  loading,
  ended,
  emptyHint,
  emptyNotice,
  streaming,
  waitingCall,
  waitingFor,
  endNote,
}: MessageListProps) {
  const { t, locale } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  const pinnedRef = useRef(true);
  pinnedRef.current = pinned;
  // Where the view was last seen. Only a position above it can be the reader's doing.
  const seenTop = useRef(0);
  // Read before this render changes anything: shorter content may have pulled the position up
  // since it was seen, and a position at the very end is nobody's scrolling.
  if (ref.current && gapBelow(ref.current) <= 1) seenTop.current = ref.current.scrollTop;
  const narrow = useMediaQuery(FOLD_QUERY);
  // Set while the view is held at what the person asked, until the request is answered or the
  // reader scrolls. `following` is what to go back to; `placed` that the view was moved there.
  const held = useRef<{ following: boolean; placed: boolean } | null>(null);
  const shownFor = useRef<string>();
  const showActivity = useShowActivity();
  const canFork = useMemo(() => forkable(entries), [entries]);
  let lastAssistant = -1;
  entries.forEach((entry, index) => {
    if (entry.kind === "assistant") lastAssistant = index;
  });

  /**
   * Whether the reader moved a held view since it was last seen. Down is always theirs; up is
   * too, unless the view is at the very end, where shorter content pulls it.
   */
  function movedByReader(element: HTMLElement) {
    const moved = element.scrollTop - seenTop.current;
    return moved > 1 || (moved < -1 && gapBelow(element) > 1);
  }

  // A position that went up, short of the very end, is the reader leaving, by however little;
  // coming back near the end follows again. New content alone moves neither, however late the
  // scroll event that sees it comes.
  function onScroll() {
    const element = ref.current;
    if (!element) return;
    const hold = held.current;
    if (hold) {
      if (!hold.placed) return;
      if (!movedByReader(element)) {
        seenTop.current = element.scrollTop;
        return;
      }
      held.current = null;
    }
    const up = element.scrollTop < seenTop.current - 1;
    seenTop.current = element.scrollTop;
    const gap = gapBelow(element);
    if (gap <= 1) setPinned(true);
    else if (up) setPinned(false);
    else if (gap <= BOTTOM_THRESHOLD) setPinned(true);
  }

  function toEnd(element: HTMLElement) {
    element.scrollTop = element.scrollHeight;
    seenTop.current = element.scrollTop;
  }

  /** Put the top of the last message the person sent just under the top of the view. */
  function showAsked(element: HTMLElement) {
    const asked = [...element.querySelectorAll(".message-user")].pop();
    if (!asked) return toEnd(element);
    element.scrollTop += asked.getBoundingClientRect().top - element.getBoundingClientRect().top - ASKED_GAP;
    seenTop.current = element.scrollTop;
    setPinned(gapBelow(element) <= 1);
  }

  function follow(element: HTMLElement) {
    const hold = held.current;
    if (hold) {
      // A list that is not drawn has no positions: it is placed when it is drawn again.
      if (element.clientHeight === 0) hold.placed = false;
      else if (hold.placed && movedByReader(element)) onScroll();
      else {
        showAsked(element);
        hold.placed = true;
      }
      return;
    }
    // The reader may have moved up with their scroll event still on the way: do not pull them back.
    if (element.scrollTop < seenTop.current - 1 && gapBelow(element) > 1) onScroll();
    else toEnd(element);
  }

  /** Stop holding the view; a reader who was following before, and did not scroll, follows again. */
  function letGo(element: HTMLElement) {
    const hold = held.current;
    if (!hold) return;
    if (hold.placed && movedByReader(element)) return onScroll();
    held.current = null;
    if (!hold.following) return;
    toEnd(element);
    setPinned(true);
  }

  // Before the paint and before any scroll event: nothing new is ever on screen unfollowed. The
  // end of a reply draws what was held back of it, so that is followed too.
  useLayoutEffect(() => {
    if (pinned && ref.current) follow(ref.current);
  }, [entries, pinned, streaming, Boolean(endNote)]);

  // Only a request that starts waiting in a narrow window moves the view, and only the first time.
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    if (waitingFor === undefined || !narrow) letGo(element);
    if (waitingFor === undefined || shownFor.current === waitingFor) return;
    shownFor.current = waitingFor;
    if (!narrow) return;
    held.current = { following: held.current?.following ?? pinnedRef.current, placed: false };
    follow(element);
  }, [waitingFor, narrow]);

  // The room can change under a transcript that is following the newest line (the activity column
  // folds open below it): follow it down again, or its last lines end up behind the edge.
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => {
      if (pinnedRef.current || held.current) follow(element);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Tool calls are not part of the conversation's prose: they live in the activity column.
  // A run of them leaves one line here that says how many and opens the column.
  // `onePerRun` gathers all of a run's calls in the line of the first one.
  type Tools = { index: number; tools: number; waiting: boolean };
  function blocksOf(part: ConversationEntry[], start: number, onePerRun: boolean) {
    const blocks: Array<{ index: number; entry: ConversationEntry } | Tools> = [];
    part.forEach((entry, offset) => {
      const index = start + offset;
      if (entry.kind !== "tool") {
        blocks.push({ index, entry });
        return;
      }
      const waiting = waitingCall !== undefined && entry.callId === waitingCall;
      const last = onePerRun ? blocks.find((block) => "tools" in block) : blocks[blocks.length - 1];
      if (last && "tools" in last) {
        last.tools += 1;
        last.waiting ||= waiting;
      } else blocks.push({ index, tools: 1, waiting });
    });
    return blocks;
  }

  const draw = (part: ConversationEntry[], start = 0, run?: Extract<ConversationEntry, { kind: "user" }>) =>
    blocksOf(part, start, run !== undefined).map((block) =>
      "tools" in block ? (
        <UsedTools key={block.index} count={block.tools} waiting={block.waiting} onOpen={showActivity ? () => showActivity(run) : null} />
      ) : (
        <Fragment key={block.index}>
          {block.entry.kind === "user" && block.entry.reopened ? <ReopenedLine reopened={block.entry.reopened} /> : null}
          <Entry
            entry={block.entry}
            onRegenerate={block.index === lastAssistant ? onRegenerate : undefined}
            canRegenerate={canRegenerate}
            onRetryFailed={block.index === entries.length - 1 && resendable(entries) ? onRetryFailed : undefined}
            onFork={onFork && canFork[block.index] ? () => onFork(block.index) : undefined}
            streaming={streaming === true && block.index === entries.length - 1}
          />
        </Fragment>
      ),
    );

  // A conversation read from its records says when each of its runs started.
  function drawRuns() {
    let previous: number | undefined;
    return runsOf(entries).map(({ user, start, entries: part }) => {
      if (user?.at === undefined) return <Fragment key={start}>{draw(part, start)}</Fragment>;
      const time = formatMessageTime(user.at, locale, previous);
      previous = user.at;
      return (
        <Fragment key={start}>
          {start === newFrom ? <div className="message-reopened"><span>{t("transcript.newFromHere")}</span></div> : null}
          <div className="message-run">
            {/* The line over a message the conversation was opened again for says when, too. */}
            {user.reopened && !isStart(user.reopened) ? null : <div className="message-when"><time dateTime={new Date(user.at).toISOString()}>{time}</time></div>}
            {draw(part, start, user)}
          </div>
        </Fragment>
      );
    });
  }

  return (
    <>
      <div
        className="messages"
        data-testid="messages"
        data-following={pinned || undefined}
        role="log"
        aria-label={t("conversation.label")}
        aria-live="polite"
        aria-atomic="false"
        aria-relevant="additions"
        ref={ref}
        onScroll={onScroll}
      >
        {loading && entries.length === 0 ? <Skeleton /> : entries.length === 0 ? (
          ended ? null : <EmptyState hint={emptyHint} notice={emptyNotice} />
        ) : (
          isTimed(entries) ? drawRuns() : draw(entries)
        )}
        {endNote}
      </div>
      {/* A strip of its own above the composer, in the layout rather than over the text:
          the control is only ever drawn where no transcript line is. */}
      {entries.length > 0 ? (
        <div className="jump-strip">
          {!pinned ? (
            <button
              type="button"
              className="jump-latest"
              onClick={() => {
                if (!ref.current) return;
                held.current = null;
                toEnd(ref.current);
                setPinned(true);
              }}
            >
              <svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M10 4v12M5 11l5 5 5-5" /></svg>
              {t("jump.latest")}
            </button>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

/**
 * "used 3 tools": what the run did, one line, with the way to its detail. A call an approval
 * waits on is not counted as used: it has its own line after the others, in the warning colour,
 * that opens the column where the approval is docked.
 */
function UsedTools({ count, waiting, onOpen }: { count: number; waiting: boolean; onOpen: (() => void) | null }) {
  const { t } = useTranslation();
  const used = waiting ? count - 1 : count;
  const label = t(used === 1 ? "transcript.usedTools.one" : "transcript.usedTools.other").replace("{n}", String(used));
  const arrow = (
    <svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M4 10h12M11 5l5 5-5 5" /></svg>
  );
  const line = (text: string, flag?: true) =>
    onOpen ? (
      <button type="button" className="used-tools" data-waiting={flag} onClick={onOpen}>{text}{arrow}</button>
    ) : (
      <span className="used-tools" data-waiting={flag}>{text}</span>
    );
  return (
    <>
      {used > 0 ? line(label) : null}
      {waiting ? line(t("runState.approval"), true) : null}
    </>
  );
}

/** A new conversation: its name, one calm line of what to do next, and nothing to pick from. */
function EmptyState({ hint, notice }: { hint?: string; notice?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className="empty-state">
      <h2 className="empty-title">{t("empty.title")}</h2>
      <p className="empty-hint">{hint ?? t("empty.hint")}</p>
      {notice}
    </div>
  );
}

/** Whether sending the last message's text again sends all of it: its files are not in the record. */
function resendable(entries: ConversationEntry[]) {
  const last = [...entries].reverse().find((entry) => entry.kind === "user");
  return last?.kind === "user" && last.text.trim() !== "" && !last.files?.length;
}

function Entry({
  entry,
  onRegenerate,
  canRegenerate,
  onRetryFailed,
  onFork,
  streaming,
}: {
  entry: ConversationEntry;
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onRetryFailed?: () => void;
  onFork?: () => void;
  streaming?: boolean;
}) {
  const { t } = useTranslation();
  switch (entry.kind) {
    case "user":
      return <article className="message message-user" data-kind="user" aria-label={t("message.you")}><div className="bubble">{entry.text}{entry.files ? <SentFiles files={entry.files} /> : null}</div><MessageActions text={entry.text} onFork={onFork} /></article>;
    case "reasoning":
      return <ReasoningBlock text={entry.text} />;
    case "assistant":
      return <article className="message message-assistant" data-kind="assistant" data-streaming={streaming ? "true" : undefined} aria-label={t("message.assistant")}><Markdown>{streaming ? settledMarkdown(entry.text) : entry.text}</Markdown><MessageActions text={entry.text} onRegenerate={onRegenerate} canRegenerate={canRegenerate} onFork={onFork} /></article>;
    case "tool":
      // Drawn by the activity column; the transcript groups these before it gets here.
      return null;
    case "terminated":
      // The run's ending is written once, in the activity column; repeating it here would say it twice.
      return null;
    case "past-ending":
      return <PastEndingLine ending={entry.ending} replied={entry.replied} onRetry={onRetryFailed} />;
  }
}

const isStart = (reopened: Reopened) => reopened !== "opening" && reopened.start === true;

/** Over the message a conversation was opened again for: that it is on its way, then when and on which model. */
function ReopenedLine({ reopened }: { reopened: Reopened }) {
  const { t, locale } = useTranslation();
  if (reopened === "opening") return <div className="message-reopened" data-opening="true"><span>{t("reopened.opening")}</span></div>;
  const { at, model, before } = reopened;
  const changed = before !== undefined;
  const name = (text: string) => <span className="model-name">{text}</span>;
  const parts: Record<string, ReactNode> = {
    "{when}": <time dateTime={new Date(at).toISOString()}>{formatReopenedAt(at, locale)}</time>,
    "{model}": name(model ?? t("reopened.defaultModel")),
    "{before}": before === undefined ? null : name(before),
  };
  const again = t(model === null || changed ? "reopened.unnamed" : "reopened.line");
  const words = [...(isStart(reopened) ? [] : [again]), ...(changed ? [t("reopened.changed")] : [])].join("\n");
  return (
    <div className="message-reopened" data-changed={changed || undefined}>
      <span>{words.split(/(\{\w+\})/).map((part, index) => <Fragment key={index}>{parts[part] ?? part}</Fragment>)}</span>
    </div>
  );
}

const PAST_ENDING_MARK = { stopped: "stopped", failed: "failed", limited: "limited", "cut-off": "stopped", "not-over": "stopped" } as const;

/** How an earlier run ended, under what there is of its reply: only said when it did not end well. */
function PastEndingLine({ ending, replied, onRetry }: { ending: PastEnding; replied: boolean; onRetry?: () => void }) {
  const { t } = useTranslation();
  return (
    <p className="run-ended" data-state={ending}>
      <StateGlyph state={PAST_ENDING_MARK[ending]} size={13} />
      <span>{t(`past.ending.${ending}.${replied ? "reply" : "noReply"}`)}</span>
      {ending === "failed" && onRetry ? <button type="button" onClick={onRetry}>{t("terminated.failed.retry")}</button> : null}
    </p>
  );
}

/** The files that went with a message, named under its text. */
function SentFiles({ files }: { files: readonly SentFile[] }) {
  const { t } = useTranslation();
  const nameOf = (file: SentFile) => {
    if (typeof file === "string") return file;
    if (file.kind === "file") return t("message.file.unnamed");
    return t("message.file.picture").replace("{type}", file.format.replace(/^image\//, "").toUpperCase());
  };
  return (
    <ul className="sent-files" aria-label={t("message.files")}>
      {files.map((file, index) => (
        <li key={index}>
          <svg aria-hidden="true" focusable="false" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="m20.5 11.5-8.9 8.9a6 6 0 0 1-8.5-8.5l9.6-9.6a4 4 0 0 1 5.7 5.7l-9.6 9.6a2 2 0 1 1-2.8-2.8l8.9-8.9" /></svg>
          <span>{nameOf(file)}</span>
        </li>
      ))}
    </ul>
  );
}

/** Copy text and say so for a moment: the button reads "Copied" before it goes back to "Copy". */
function useCopy(): { copied: boolean; copy: (text: string) => Promise<void> } {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(() => () => clearTimeout(timer.current), []);
  return {
    copied,
    async copy(text) {
      if (!(await copyText(text))) return;
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    },
  };
}

function MessageActions({ text, onRegenerate, canRegenerate, onFork }: { text: string; onRegenerate?: () => void; canRegenerate?: boolean; onFork?: () => void }) {
  const { t } = useTranslation();
  const { copied, copy } = useCopy();
  return <div className="message-actions">
    <button type="button" onClick={() => void copy(text)}>{copied ? t("action.copied") : t("action.copy")}</button>
    {onFork ? <button type="button" onClick={onFork}>{t("action.fork")}</button> : null}
    {onRegenerate ? <button type="button" disabled={canRegenerate === false} onClick={onRegenerate}>{t("action.regenerate")}</button> : null}
  </div>;
}

function ReasoningBlock({ text }: { text: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const detailId = useId();
  if (!text) return null;
  return <div className="reasoning-block" data-testid="reasoning" data-open={open}>
    <button type="button" className="reasoning-toggle" aria-expanded={open} aria-controls={detailId} onClick={() => setOpen((value) => !value)}><span className="caret" aria-hidden="true">▶</span> {t("reasoning.label")}</button>
    {open ? <div id={detailId} className="reasoning-text" role="region" aria-label={t("reasoning.details")}>{text}</div> : null}
  </div>;
}

function Markdown({ children }: { children: string }) {
  return <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm, remarkCjkEmphasis]} rehypePlugins={[rehypeHighlight]} components={{ pre: CodeBlock }}>{children}</ReactMarkdown></div>;
}

function CodeBlock({ children, ...props }: ComponentPropsWithoutRef<"pre">) {
  const { t } = useTranslation();
  const ref = useRef<HTMLPreElement>(null);
  const { copied, copy } = useCopy();
  const className = isValidElement<{ className?: string }>(children) ? children.props.className : undefined;
  const language = /language-([^\s]+)/.exec(className ?? "")?.[1] ?? "";
  return <div className="code-block">
    <div className="code-head">
      <span className="code-lang">{language}</span>
      <button type="button" className="code-copy" aria-label={t("action.copyCode")} onClick={() => void copy(ref.current?.textContent ?? "")}>{copied ? t("action.copied") : t("action.copy")}</button>
    </div>
    <pre {...props} ref={ref}>{children}</pre>
  </div>;
}

function Skeleton() {
  return <div className="skeleton" data-testid="skeleton" aria-hidden="true">{Array.from({ length: 3 }, (_, index) => <div key={index} className="skeleton-row" />)}</div>;
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the browser-supported legacy path.
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.focus();
    area.select();
    const copied = document.execCommand("copy");
    document.body.removeChild(area);
    return copied;
  } catch {
    return false;
  }
}
