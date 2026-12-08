import { useEffect, useId, useRef, useState, type ComponentPropsWithoutRef } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

import { useTranslation } from "../i18n/i18n";
import type { ConversationEntry } from "../state/chat";
import { describeToolInput } from "../toolInput";
import { terminationReasonLabel } from "../vocabulary";

const BOTTOM_THRESHOLD = 40;
/** Web's starter prompts (translation keys); a host with different affordances passes its own. */
const EXAMPLE_KEYS = ["empty.example.summarize", "empty.example.explain", "empty.example.tools"];

/** A tool record of the conversation, as `MessageList` draws it. */
export type MessageListToolEntry = Extract<ConversationEntry, { kind: "tool" }>;

/** What a host says about one tool row: the word on the row and, in its detail, why. */
export interface ToolRowDescription {
  label: string;
  reason?: string;
  /**
   * The row's result section: `null` leaves it out, a string is shown in place of the
   * recorded result, absent keeps the recorded result as it always was.
   */
  result?: string | null;
}

export type DescribeToolRow = (tool: MessageListToolEntry) => ToolRowDescription;

export interface MessageListProps {
  entries: ConversationEntry[];
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onExample?: (prompt: string) => void;
  onFork?: (sequence: number) => void;
  onAttachReference?: (reference: string) => void;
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
  /**
   * Label a call the working scope refused as its own outcome rather than as a
   * failure. Off by default, so a host that does not ask keeps its labels.
   */
  showScopeRefusals?: boolean;
  /**
   * Let the host word a tool row: its label replaces the shared one and its reason, when
   * it has one, is shown in the row's detail. Absent, the row reads as it always has.
   */
  describeToolRow?: DescribeToolRow;
}

export function MessageList({
  entries,
  onRegenerate,
  canRegenerate,
  onExample,
  onFork,
  onAttachReference,
  onRetry,
  loading,
  examples,
  showScopeRefusals,
  describeToolRow,
}: MessageListProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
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

  return (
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
        entries.map((entry, index) => (
          <Entry
            key={index}
            entry={entry}
            onRegenerate={index === lastAssistant ? onRegenerate : undefined}
            canRegenerate={canRegenerate}
            onFork={onFork ? () => onFork(index + 1) : undefined}
            onAttachReference={onAttachReference}
            onRetry={index === entries.length - 1 ? onRetry : undefined}
            showScopeRefusals={showScopeRefusals}
            describeToolRow={describeToolRow}
          />
        ))
      )}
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
          {t("jump.latest")}
        </button>
      ) : null}
    </div>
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
  onAttachReference,
  onRetry,
  showScopeRefusals,
  describeToolRow,
}: {
  entry: ConversationEntry;
  onRegenerate?: () => void;
  canRegenerate?: boolean;
  onFork?: () => void;
  onAttachReference?: (reference: string) => void;
  onRetry?: () => void;
  showScopeRefusals?: boolean;
  describeToolRow?: DescribeToolRow;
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
      return <ToolCard entry={entry} onAttachReference={onAttachReference} showScopeRefusals={showScopeRefusals} describeToolRow={describeToolRow} />;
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

function MessageActions({ text, onRegenerate, canRegenerate, onFork }: { text: string; onRegenerate?: () => void; canRegenerate?: boolean; onFork?: () => void }) {
  const { t } = useTranslation();
  return <div className="message-actions">
    <button type="button" onClick={() => void copyText(text)}>{t("action.copy")}</button>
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

function ToolCard({ entry, onAttachReference, showScopeRefusals, describeToolRow }: { entry: MessageListToolEntry; onAttachReference?: (reference: string) => void; showScopeRefusals?: boolean; describeToolRow?: DescribeToolRow }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const state = toolRowState(entry, showScopeRefusals);
  const answerText = entry.answer ? t("toolRow.answered").replace("{answer}", entry.answer.join(", ")) : "";
  const hostRow = describeToolRow?.(entry);
  const label = hostRow ? hostRow.label : state === "answered" ? answerText : t(`toolRow.state.${state}`);
  const reason = hostRow?.reason;
  const input = describeToolInput(entry.input);
  const hostResult = hostRow?.result;
  const resultText = typeof hostResult === "string" ? hostResult : entry.result;
  const hasResult = resultText !== undefined;
  const finished = entry.outcome !== undefined;
  const showResult = finished && hostResult !== null;
  return <div className="tool-card" data-open={open} data-testid="tool-card">
    <button type="button" className="tool-card-header" aria-expanded={open} aria-controls={detailId} onClick={() => setOpen((value) => !value)}><span className="caret" aria-hidden="true">▶</span><span className="tool-name">{entry.name}</span><span className="tool-status" data-state={state} title={state === "answered" ? label : undefined}><span className="tool-status-dot" aria-hidden="true" /><span className="tool-status-text">{label}</span></span></button>
    {entry.artifactReference ? <div className="tool-reference" aria-label={t("toolRow.reference")}><code>{entry.artifactReference}</code>{onAttachReference ? <button type="button" onClick={() => onAttachReference(entry.artifactReference as string)}>{t("toolRow.attachReference")}</button> : null}</div> : null}
    {open ? <div id={detailId} className="tool-detail" role="region" aria-label={t("toolRow.details").replace("{name}", entry.name)}>
      {reason ? <p className="tool-reason">{reason}</p> : null}
      {input ? <section className="tool-io"><h4 className="tool-io-label">{t("toolRow.input")}</h4>{input.kind === "rows" ? <dl className="tool-io-rows" role="group" aria-label={t("toolRow.input")} tabIndex={0}>{input.rows.map(({ key, value, omitted }, index) => <div key={`${key}-${index}`} className="tool-io-row"><dt>{key}</dt><dd>{value}{omitted > 0 ? <span className="tool-io-omitted">{t("toolInput.omitted").replace("{count}", String(omitted))}</span> : null}</dd></div>)}</dl> : <p className="tool-io-value" role="group" aria-label={t("toolRow.input")} tabIndex={0}>{input.text}{input.omitted > 0 ? <span className="tool-io-omitted">{t("toolInput.omitted").replace("{count}", String(input.omitted))}</span> : null}</p>}</section> : null}
      {showResult ? <section className="tool-io"><h4 className="tool-io-label">{t("toolRow.result")}</h4><p className="tool-io-value" data-empty={hasResult ? undefined : "true"} {...(hasResult ? { role: "group", "aria-label": t("toolRow.result"), tabIndex: 0 } : {})}>{hasResult ? resultText : t("toolRow.noResult")}</p></section> : null}
      {!input && !finished ? <p className="tool-io-value">{t("toolRow.state.running")}</p> : null}
    </div> : null}
  </div>;
}

/**
 * What the row says it is. A denial or an answer is the user's own act, so it outranks "success".
 * A scope refusal is a failure the host asked to see apart from a broken tool.
 */
function toolRowState(entry: Extract<ConversationEntry, { kind: "tool" }>, showScopeRefusals?: boolean): "running" | "success" | "failure" | "denied" | "outOfScope" | "answered" {
  if (entry.denied) return "denied";
  if (entry.outcome === "failure" && showScopeRefusals && entry.outOfScope) return "outOfScope";
  if (entry.outcome === "failure") return "failure";
  if (entry.answer) return "answered";
  return entry.outcome ?? "running";
}

function Markdown({ children }: { children: string }) {
  return <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]} components={{ pre: CodeBlock }}>{children}</ReactMarkdown></div>;
}

function CodeBlock({ children, ...props }: ComponentPropsWithoutRef<"pre">) {
  const { t } = useTranslation();
  const ref = useRef<HTMLPreElement>(null);
  return <div className="code-block"><button type="button" className="code-copy" aria-label={t("action.copyCode")} onClick={() => void copyText(ref.current?.textContent ?? "")}>{t("action.copy")}</button><pre {...props} ref={ref}>{children}</pre></div>;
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
