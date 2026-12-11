import { isValidElement, useEffect, useId, useRef, useState, type ComponentPropsWithoutRef, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

import { useTranslation } from "../i18n/i18n";
import { remarkCjkEmphasis } from "../markdown/cjkEmphasis";
import type { ConversationEntry } from "../state/chat";
import { useShowActivity } from "./ShellFrame";

const BOTTOM_THRESHOLD = 40;

export interface MessageListProps {
  entries: ConversationEntry[];
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onFork?: (sequence: number) => void;
  loading?: boolean;
  /** The one line of what to do next in a new conversation. Absent, the shared line is used. */
  emptyHint?: string;
  /** What else a new conversation needs said, drawn under that line (the desktop's no-folder notice). */
  emptyNotice?: ReactNode;
  /** The reply is still being written: a caret follows the end of its text. */
  streaming?: boolean;
  /** The call an approval is waiting on: the line for its run of calls says so. */
  waitingCall?: string;
}

export function MessageList({
  entries,
  onRegenerate,
  canRegenerate,
  onFork,
  loading,
  emptyHint,
  emptyNotice,
  streaming,
  waitingCall,
}: MessageListProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  const pinnedRef = useRef(true);
  pinnedRef.current = pinned;
  const showActivity = useShowActivity();
  let lastAssistant = -1;
  entries.forEach((entry, index) => {
    if (entry.kind === "assistant") lastAssistant = index;
  });

  function onScroll() {
    const element = ref.current;
    if (!element) return;
    setPinned(element.scrollHeight - element.scrollTop - element.clientHeight <= BOTTOM_THRESHOLD);
  }

  useEffect(() => {
    if (pinned && ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [entries, pinned]);

  // The room can change under a transcript that is following the newest line (the activity column
  // folds open below it): follow it down again, or its last lines end up behind the edge.
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => {
      if (pinnedRef.current) element.scrollTop = element.scrollHeight;
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Tool calls are not part of the conversation's prose: they live in the activity column.
  // A run of them leaves one line here that says how many and opens the column.
  const blocks: Array<{ index: number; entry: ConversationEntry } | { index: number; tools: number; waiting: boolean }> = [];
  entries.forEach((entry, index) => {
    if (entry.kind !== "tool") {
      blocks.push({ index, entry });
      return;
    }
    const waiting = waitingCall !== undefined && entry.callId === waitingCall;
    const last = blocks[blocks.length - 1];
    if (last && "tools" in last) {
      last.tools += 1;
      last.waiting ||= waiting;
    } else blocks.push({ index, tools: 1, waiting });
  });

  return (
    <>
      <div
        className="messages"
        data-testid="messages"
        role="log"
        aria-label={t("conversation.label")}
        aria-live="polite"
        aria-atomic="false"
        aria-relevant="additions"
        ref={ref}
        onScroll={onScroll}
      >
        {loading && entries.length === 0 ? <Skeleton /> : entries.length === 0 ? (
          <EmptyState hint={emptyHint} notice={emptyNotice} />
        ) : (
          blocks.map((block) =>
            "tools" in block ? (
              <UsedTools key={block.index} count={block.tools} waiting={block.waiting} onOpen={showActivity} />
            ) : (
              <Entry
                key={block.index}
                entry={block.entry}
                onRegenerate={block.index === lastAssistant ? onRegenerate : undefined}
                canRegenerate={canRegenerate}
                onFork={onFork ? () => onFork(block.index + 1) : undefined}
                streaming={streaming === true && block.index === entries.length - 1}
              />
            ),
          )
        )}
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
                ref.current.scrollTop = ref.current.scrollHeight;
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

function Entry({
  entry,
  onRegenerate,
  canRegenerate,
  onFork,
  streaming,
}: {
  entry: ConversationEntry;
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onFork?: () => void;
  streaming?: boolean;
}) {
  const { t } = useTranslation();
  switch (entry.kind) {
    case "user":
      return <article className="message message-user" data-kind="user" aria-label={t("message.you")}><div className="bubble">{entry.text}</div><MessageActions text={entry.text} onFork={onFork} /></article>;
    case "reasoning":
      return <ReasoningBlock text={entry.text} />;
    case "assistant":
      return <article className="message message-assistant" data-kind="assistant" data-streaming={streaming ? "true" : undefined} aria-label={t("message.assistant")}><Markdown>{entry.text}</Markdown><MessageActions text={entry.text} onRegenerate={onRegenerate} canRegenerate={canRegenerate} onFork={onFork} /></article>;
    case "tool":
      // Drawn by the activity column; the transcript groups these before it gets here.
      return null;
    case "terminated":
      // The run's ending is written once, in the activity column; repeating it here would say it twice.
      return null;
  }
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
