import { isValidElement, useEffect, useId, useRef, useState, type ComponentPropsWithoutRef } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

import { useTranslation } from "../i18n/i18n";
import type { ConversationEntry } from "../state/chat";
import { useShowActivity } from "./ShellFrame";
import { terminationReasonLabel } from "../vocabulary";

const BOTTOM_THRESHOLD = 40;
/** Web's starter prompts (translation keys); a host with different affordances passes its own. */
const EXAMPLE_KEYS = ["empty.example.summarize", "empty.example.explain", "empty.example.tools"];

export interface MessageListProps {
  entries: ConversationEntry[];
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onExample?: (prompt: string) => void;
  onFork?: (sequence: number) => void;
  /** Send the last message again; offered on the run-ended line of a run that ended in an error. */
  onRetry?: () => void;
  loading?: boolean;
  /**
   * Starter prompts for the empty state. Defaults to Web's set, which offers to
   * summarize an attachment — a host without an attach control passes its own
   * rather than showing a chip for something the user cannot do.
   */
  examples?: readonly string[];
  /** Accepted for existing hosts. The empty page no longer shows an instruction line. */
  emptyHint?: string;
}

export function MessageList({
  entries,
  onRegenerate,
  canRegenerate,
  onExample,
  onFork,
  onRetry,
  loading,
  examples,
}: MessageListProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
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

  // Tool calls are not part of the conversation's prose: they live in the activity column.
  // A run of them leaves one line here that says how many and opens the column.
  const blocks: Array<{ index: number; entry: ConversationEntry } | { index: number; tools: number }> = [];
  entries.forEach((entry, index) => {
    if (entry.kind !== "tool") {
      blocks.push({ index, entry });
      return;
    }
    const last = blocks[blocks.length - 1];
    if (last && "tools" in last) last.tools += 1;
    else blocks.push({ index, tools: 1 });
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
          <EmptyState onExample={onExample} examples={examples} />
        ) : (
          blocks.map((block) =>
            "tools" in block ? (
              <UsedTools key={block.index} count={block.tools} onOpen={showActivity} />
            ) : (
              <Entry
                key={block.index}
                entry={block.entry}
                onRegenerate={block.index === lastAssistant ? onRegenerate : undefined}
                canRegenerate={canRegenerate}
                onFork={onFork ? () => onFork(block.index + 1) : undefined}
                onRetry={block.index === entries.length - 1 ? onRetry : undefined}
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

/** "used 3 tools": what the run did, one line, with the way to its detail. */
function UsedTools({ count, onOpen }: { count: number; onOpen: (() => void) | null }) {
  const { t } = useTranslation();
  const label = t(count === 1 ? "transcript.usedTools.one" : "transcript.usedTools.other").replace("{n}", String(count));
  const arrow = (
    <svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M4 10h12M11 5l5 5-5 5" /></svg>
  );
  return onOpen ? (
    <button type="button" className="used-tools" onClick={onOpen}>{label}{arrow}</button>
  ) : (
    <span className="used-tools">{label}</span>
  );
}

function EmptyState({
  onExample,
  examples,
}: {
  onExample?: (prompt: string) => void;
  examples?: readonly string[];
}) {
  const { t } = useTranslation();
  const prompts = examples ?? EXAMPLE_KEYS.map((key) => t(key));
  return (
    <div className="empty-state">
      <h2 className="empty-title">{t("empty.title")}</h2>
      {/* A prompt with no handler is a button that does nothing, so a host that
          does not wire `onExample` gets no prompts rather than dead ones. */}
      {onExample && (
        <div className="empty-examples">
          {prompts.map((example) => (
            <button
              key={example}
              type="button"
              className="example-line"
              onClick={() => onExample(example)}
            >
              {example}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function Entry({
  entry,
  onRegenerate,
  canRegenerate,
  onFork,
  onRetry,
}: {
  entry: ConversationEntry;
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onFork?: () => void;
  onRetry?: () => void;
}) {
  const { t } = useTranslation();
  switch (entry.kind) {
    case "user":
      return <article className="message message-user" data-kind="user" aria-label={t("message.you")}><div className="bubble">{entry.text}</div><MessageActions text={entry.text} onFork={onFork} /></article>;
    case "reasoning":
      return <ReasoningBlock text={entry.text} />;
    case "assistant":
      return <article className="message message-assistant" data-kind="assistant" aria-label={t("message.assistant")}><Markdown>{entry.text}</Markdown><MessageActions text={entry.text} onRegenerate={onRegenerate} canRegenerate={canRegenerate} onFork={onFork} /></article>;
    case "tool":
      // Drawn by the activity column; the transcript groups these before it gets here.
      return null;
    case "terminated":
      return <RunEnded entry={entry} onRetry={onRetry} />;
  }
}

function RunEnded({ entry, onRetry }: { entry: Extract<ConversationEntry, { kind: "terminated" }>; onRetry?: () => void }) {
  const { t } = useTranslation();
  const { reason, turns } = entry;
  const count = turns === undefined ? null : t(turns === 1 ? "terminated.turn.one" : "terminated.turn.other").replace("{n}", String(turns));
  if (reason === "unrecoverable-error") {
    // An error ending is not a normal ending: it says the reply is incomplete and offers to
    // send the same message again. The event carries no cause, so none is named.
    return <div className="terminated-marker run-failed" data-reason={reason}>
      <span className="run-failed-text">
        <span className="run-failed-message">
          <svg className="run-failed-icon" aria-hidden="true" viewBox="0 0 16 16" width="14" height="14"><path d="M8 1.5 15 14H1L8 1.5Z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /><path d="M8 6v3.5M8 11.5v.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></svg>
          <span className="reason">{t("terminated.failed.title")}</span>
          <span className="run-failed-detail">{t("terminated.failed.detail")}</span>
          {count ? <span className="run-failed-count">({count})</span> : null}
        </span>
        {onRetry ? <button type="button" className="run-failed-retry" onClick={onRetry}>{t("terminated.failed.retry")}</button> : null}
      </span>
    </div>;
  }
  const label = entry.byUser ? "terminated.reason.stoppedByUser" : terminationReasonLabel(reason);
  return <div className="terminated-marker" data-reason={reason}>{t("terminated.label")} &mdash; <span className="reason">{t(label)}</span>{count ? <> ({count})</> : null}</div>;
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
  return <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]} components={{ pre: CodeBlock }}>{children}</ReactMarkdown></div>;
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
