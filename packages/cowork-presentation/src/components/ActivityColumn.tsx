/**
 * The activity column's content (issue #71): the run's state in words, then one entry per
 * tool call, then the files the run touched.
 *
 * It reads the conversation's own records and nothing else. The places other parts of the
 * column fill are slots: `top` for what is waiting for the person (an approval or a
 * question), `ending` for how the run ended, and `children` for the foot of the column (the
 * inspection section). The run's warnings sit between the head and the scrolling body.
 */

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import {
  ENTRY_MARK,
  describeTarget,
  entryElapsed,
  entryState,
  firstLine,
  limitOf,
  runElapsed,
  runsOf,
  summarizeResult,
  touchedFiles,
  wasStopped,
  type EntryState,
  type ResultSummary,
  type ToolRecord,
} from "../activity";
import { formatMessageTime } from "../conversations";
import { useTranslation } from "../i18n/i18n";
import { chatRunState, runStateKey, ENDED_STATES, type RunState } from "../runState";
import { isTimed, type ChatState } from "../state/chat";
import { describeToolInput } from "../toolInput";
import { RunEnding, endingOf } from "./RunEnding";
import { RunNotices } from "./RunNotices";
import { useShownRun } from "./ShellFrame";
import { StateGlyph, StateMark } from "./StateMark";

/** A tool record of the conversation, as the column draws it. */
export type MessageListToolEntry = ToolRecord;

/** What a host says about one tool entry: the word on it and, in its detail, why. */
export interface ToolRowDescription {
  label: string;
  reason?: string;
  /**
   * The entry's result section: `null` leaves it out, a string is shown in place of the
   * recorded result, absent keeps the recorded result as it always was.
   */
  result?: string | null;
  /** The icon the entry carries once it has ended, when the host knows better than the outcome does. */
  mark?: RunState;
}

/** What a host is told about an entry beyond its record. */
export interface ToolRowContext {
  /** The call has no result and its run is over (stopped, failed or lost), so none will come. */
  cancelled: boolean;
}

export type DescribeToolRow = (tool: MessageListToolEntry, context?: ToolRowContext) => ToolRowDescription;

export interface ActivityColumnProps {
  chat: ChatState;
  /**
   * The conversation is only read, so no run's state, ending or files are shown. "unread" while
   * its records are not there (loading, failed): then nothing is said about its tools either.
   */
  past?: "read" | "unread";
  /** The model the run uses, when the host knows it. */
  model?: string | null;
  /** Let the host word an entry: its label replaces the shared one for a call that did not complete. */
  describeToolRow?: DescribeToolRow;
  /** Label a call the working scope refused as its own outcome rather than as a failure. */
  showScopeRefusals?: boolean;
  onAttachReference?: (reference: string) => void;
  /** The time to measure from, for a host or test that needs a still picture. Absent, the clock runs. */
  now?: number;
  /** What waits for the person, drawn first. */
  top?: ReactNode;
  /** Replaces the shared ending (see `onRetry`, `onFollowUp`), drawn after the timeline. */
  ending?: ReactNode;
  /** Send the last message again: the action of a run that failed. Absent, the ending offers none. */
  onRetry?: () => void;
  /** False holds the Retry button while no message can be sent; the card keeps its size. */
  canRetry?: boolean;
  /** Carry on in the composer: the action of a run that hit a limit. Absent, the ending offers none. */
  onFollowUp?: () => void;
  /** What sits at the foot of the column, under the scrolling body: the inspection section. */
  children?: ReactNode;
}

/** The current time, ticking each second while something is running. */
function useNow(running: boolean, fixed?: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running || fixed !== undefined) return undefined;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running, fixed]);
  return fixed ?? now;
}

/** 0:49, or 1:02:03 past the hour. */
function clock(ms: number): string {
  const total = Math.floor(ms / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}` : `${minutes}:${seconds}`;
}

/** How near the end counts as at the end: a person reading the last entry has not scrolled away. */
const FOLLOW_THRESHOLD = 40;

/** The room kept above the newest entry, so its top border and mark are not cut by the column's edge. */
const NEWEST_GAP = 8;

/**
 * Where following the newest entry puts the column: its end, unless the end would cut the top of
 * the newest entry (a short column, the files touched after it), in which case the entry's top.
 */
function followTop(body: HTMLElement): number {
  const newest = Array.from(body.querySelectorAll<HTMLElement>(".timeline > li:last-child")).pop();
  if (!newest) return body.scrollHeight;
  const aligned = Math.max(0, newest.offsetTop - NEWEST_GAP);
  return aligned < body.scrollHeight - body.clientHeight ? aligned : body.scrollHeight;
}

export function ActivityColumn({
  chat,
  past,
  model,
  describeToolRow,
  showScopeRefusals,
  onAttachReference,
  now: fixedNow,
  top,
  ending,
  onRetry,
  canRetry,
  onFollowUp,
  children,
}: ActivityColumnProps) {
  const { t, locale } = useTranslation();
  const state = chatRunState(chat);
  const now = useNow(chat.status === "running", fixedNow);
  const tools = chat.entries.filter((entry): entry is ToolRecord => entry.kind === "tool");
  // A conversation read from its records has its tools under the run they belong to.
  const timed = isTimed(chat.entries);
  const runs = timed ? runsOf(chat.entries) : [];
  const groups = runs.filter((run) => run.entries.some((entry) => entry.kind === "tool"));
  const files = past ? [] : touchedFiles(chat);
  const elapsed = runElapsed(chat, now);
  const ended = (ENDED_STATES as readonly RunState[]).includes(state);
  // The run's ending is the last entry of the timeline, unless the host brings its own.
  const sharedEnding = ending === undefined && endingOf(chat) !== undefined;
  // The column follows its newest entry, so a call that is running is not left under the foot of a
  // short column. It goes to the top when something starts to wait for the person, whose block sits
  // there, and stays put until that is answered, and wherever the person scrolled it to.
  const bodyRef = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const holdTop = Boolean(top);
  /** Where the column was put for what waits; the scroll event of that move is not the person's. */
  const heldAt = useRef(0);
  const runStart = chat.timing?.runStartedAt;
  // Another conversation that was read opens at its newest entry too.
  const readFrom = timed ? chat.entries[0] : undefined;
  useEffect(() => {
    following.current = true;
  }, [runStart, readFrom]);
  useEffect(() => {
    const body = bodyRef.current;
    if (!body || !holdTop) return;
    body.scrollTop = 0;
    // A block taller than the column: keep the button that has the focus in view.
    const focused = document.activeElement;
    if (focused && focused !== body && body.contains(focused)) focused.scrollIntoView?.({ block: "nearest" });
    heldAt.current = body.scrollTop;
  }, [holdTop]);
  useEffect(() => {
    const body = bodyRef.current;
    if (body && following.current && !holdTop) body.scrollTop = followTop(body);
  }, [chat.entries, state, holdTop]);
  useEffect(() => {
    const body = bodyRef.current;
    if (!body || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => {
      if (following.current && !holdTop) body.scrollTop = followTop(body);
    });
    observer.observe(body);
    return () => observer.disconnect();
  }, [holdTop]);
  // The transcript asked for one run's tools: go there, and stay there while the column unfolds.
  const shownRun = useShownRun();
  const headingId = useId();
  useEffect(() => {
    const body = bodyRef.current;
    const group = body?.querySelector<HTMLElement>(".tool-run[aria-current]");
    if (!body || !group) return;
    following.current = false;
    body.scrollTop = group.offsetTop;
  }, [shownRun]);
  // A call left without a result in a run that ended `cancelled` was cut by the stop.
  const stopped = state === "stopped";
  const drawTools = (part: ToolRecord[], partChat: ChatState, cut: boolean) =>
    part.map((entry, index) => (
      // Only within one run is a call's id sure to be its own.
      <li key={timed ? index : entry.callId} className="timeline-entry" data-state={entryState(entry, partChat, showScopeRefusals)}>
        <ToolEntry
          entry={entry}
          chat={partChat}
          now={now}
          stopped={cut}
          describeToolRow={describeToolRow}
          showScopeRefusals={showScopeRefusals}
          onAttachReference={onAttachReference}
        />
      </li>
    ));
  const drawnEnding = sharedEnding ? <RunEnding chat={chat} onRetry={onRetry} canRetry={canRetry} onFollowUp={onFollowUp} /> : null;
  const lastRun = runs[runs.length - 1];

  return (
    <>
      <div className="activity-head">
        <div className="activity-top">
          <h2>{t("activity.label")}</h2>
          {/* A run that ended before it took a second has no time worth saying: no "elapsed 0:00". */}
          {elapsed !== undefined && !(ended && elapsed < 1000) ? (
            <span className="activity-elapsed">{t("activity.elapsed").replace("{time}", clock(elapsed))}</span>
          ) : null}
        </div>
        {past ? (
          past === "read" && tools.length > 0 ? <p className="activity-note">{t("past.tools")}</p> : null
        ) : (
          <div className={`run-state state-${state}`} data-state={state} aria-live="polite" aria-atomic="true">
            <StateMark state={state} />
            <span className="run-state-word">{t(runStateKey(state))}</span>
            {model ? <span className="run-state-model">{model}</span> : null}
          </div>
        )}
      </div>
      <RunNotices chat={chat} endingCard={ending === undefined} />
      <div
        className="activity-body"
        ref={bodyRef}
        onScroll={(event) => {
          const body = event.currentTarget;
          if (holdTop && body.scrollTop === heldAt.current) return;
          following.current =
            body.scrollTop >= Math.min(followTop(body), body.scrollHeight - body.clientHeight) - FOLLOW_THRESHOLD;
        }}
      >
        {top}
        {tools.length === 0 && past !== "unread" ? (
          <p className="activity-hint">{t(past ? "past.noTools" : ended ? "activity.noTools" : "activity.hint")}</p>
        ) : null}
        {groups.map((run) => {
          const last = run === lastRun;
          const at = run.user?.at;
          const id = `${headingId}-${run.start}`;
          return (
            <section
              key={run.start}
              className="tool-run"
              aria-labelledby={at === undefined ? undefined : id}
              aria-current={run.user !== undefined && run.user === shownRun?.start ? "true" : undefined}
            >
              {at === undefined ? null : <h3 id={id}><time dateTime={new Date(at).toISOString()}>{formatMessageTime(at, locale)}</time></h3>}
              <ol className="timeline" aria-label={t("activity.timeline")}>
                {drawTools(
                  run.entries.filter((entry): entry is ToolRecord => entry.kind === "tool"),
                  // Only the last run can be going or have something waiting.
                  last ? { ...chat, entries: run.entries } : { ...chat, entries: run.entries, status: "idle", pendingApproval: undefined },
                  wasStopped(run),
                )}
                {last ? drawnEnding : null}
              </ol>
            </section>
          );
        })}
        {timed ? (
          drawnEnding && !groups.includes(lastRun!) ? <ol className="timeline" aria-label={t("activity.timeline")}>{drawnEnding}</ol> : null
        ) : tools.length > 0 || sharedEnding ? (
          <ol className="timeline" aria-label={t("activity.timeline")}>
            {drawTools(tools, chat, stopped)}
            {drawnEnding}
          </ol>
        ) : null}
        {ending}
        {files.length > 0 ? (
          <section className="files-touched" aria-label={t("activity.files")}>
            <h3>{t("activity.files")}</h3>
            <ul>
              {files.map((file) => (
                <li key={file.path}>
                  <span className="file-path">{file.path}</span>
                  <span className="file-state" data-state={file.state}>{t(`activity.file.${file.state}`)}</span>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
      </div>
      {children}
    </>
  );
}

function duration(ms: number, t: (key: string) => string): string {
  if (ms < 1000) return `${Math.round(ms)} ${t("activity.unit.ms")}`;
  const seconds = ms / 1000;
  const shown = seconds < 10 ? seconds.toFixed(seconds < 2 ? 2 : 1) : String(Math.round(seconds));
  return `${shown} ${t("activity.unit.s")}`;
}

function resultWords(summary: ResultSummary, t: (key: string) => string): string {
  switch (summary.kind) {
    case "matches": {
      const key = summary.matches === 1 ? "one" : summary.files === 1 ? "inOne" : "other";
      return t(`activity.result.matches.${key}`).replace("{n}", String(summary.matches)).replace("{files}", String(summary.files));
    }
    case "lines":
      return t(summary.n === 1 ? "activity.result.lines.one" : "activity.result.lines.other").replace("{n}", String(summary.n));
    case "files":
      return t(summary.n === 1 ? "activity.result.files.one" : "activity.result.files.other").replace("{n}", String(summary.n));
    case "wrote":
      return t("activity.result.wrote").replace("{n}", String(summary.n));
    case "edited":
      return t("activity.result.edited");
    case "none":
      return t("activity.result.none");
    case "done":
      return t("activity.result.done");
    case "text":
      return summary.text;
  }
}

function ToolEntry({
  entry,
  chat,
  now,
  stopped,
  describeToolRow,
  showScopeRefusals,
  onAttachReference,
}: {
  entry: ToolRecord;
  chat: ChatState;
  now: number;
  stopped: boolean;
  describeToolRow?: DescribeToolRow;
  showScopeRefusals?: boolean;
  onAttachReference?: (reference: string) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const state: EntryState = entryState(entry, chat, showScopeRefusals);
  const cancelled = state === "interrupted" && stopped;
  const hostRow = describeToolRow?.(entry, { cancelled: state === "interrupted" });
  const finished = entry.outcome !== undefined;
  const mark: RunState = (state !== "running" && state !== "waiting" ? hostRow?.mark : undefined) ?? ENTRY_MARK[state];
  const elapsed = entryElapsed(entry, chat, now);
  const limit = limitOf(entry.input);
  const showProgress = state === "running" && limit !== undefined && elapsed !== undefined;
  const target = describeTarget(entry.input, t("activity.target.in"));
  const input = describeToolInput(entry.input);
  const hostResult = hostRow?.result;
  const resultText = typeof hostResult === "string" ? hostResult : entry.result;
  const showResult = finished && hostResult !== null;

  const answerText = entry.answer ? t("toolRow.answered").replace("{answer}", entry.answer.join(", ")) : "";
  let status: string;
  let resultLine: string | undefined;
  switch (state) {
    case "running":
      status = hostRow?.label ?? t("toolRow.state.running");
      break;
    case "waiting":
      status = t("activity.waiting");
      break;
    case "interrupted":
      status = hostRow?.label ?? t(cancelled ? "activity.cancelled" : "activity.interrupted");
      break;
    case "noResult":
      status = t("activity.noResult");
      break;
    case "answered":
      status = hostRow ? hostRow.label : answerText;
      break;
    case "denied":
      status = hostRow?.label ?? t("toolRow.state.denied");
      break;
    case "outOfScope":
      status = hostRow?.label ?? t("toolRow.state.outOfScope");
      break;
    case "failure":
      status = hostRow?.label ?? firstLine(entry.result) ?? t("toolRow.state.failure");
      break;
    case "success": {
      const summary = summarizeResult(entry.name, entry.input, entry.result);
      // A host that words its outcomes keeps its word on the line; the result follows it.
      if (!hostRow) status = resultWords(summary, t);
      else {
        status = hostRow.label;
        if (summary.kind !== "done") resultLine = resultWords(summary, t);
      }
      break;
    }
  }

  return (
    <>
      <span className={`state-mark state-${mark}`} data-state={mark} aria-hidden="true">
        <StateGlyph state={mark} size={16} />
      </span>
      <div className="tool-card" data-open={open} data-testid="tool-card" data-state={state}>
        <button type="button" className="tool-card-header" aria-expanded={open} aria-controls={detailId} onClick={() => setOpen((value) => !value)}>
          <span className="tool-name">{entry.name}</span>
          {elapsed !== undefined ? <span className="tool-time">{duration(elapsed, t)}</span> : <span />}
          {target ? <span className="tool-target">{target}</span> : null}
          <span className="caret" aria-hidden="true">▸</span>
        </button>
        {showProgress ? (
          <>
            <div
              className="tool-progress"
              role="progressbar"
              aria-label={entry.name}
              aria-valuemin={0}
              aria-valuemax={Math.round(limit / 1000)}
              aria-valuenow={Math.min(Math.round(elapsed / 1000), Math.round(limit / 1000))}
            >
              <i style={{ width: `${Math.min(100, Math.round((elapsed / limit) * 100))}%` }} />
            </div>
            <div className="tool-limit">
              <span>{t("activity.entryElapsed").replace("{time}", duration(elapsed, t))}</span>
              <span>{t("activity.limit").replace("{time}", duration(limit, t))}</span>
            </div>
          </>
        ) : (
          <div className="tool-status" data-state={state} title={resultLine ? `${status} · ${resultLine}` : status}>
            {state === "running" ? null : <StateGlyph state={mark} size={13} />}
            <span className="tool-status-text">{status}</span>
            {resultLine ? <span className="tool-result">{resultLine}</span> : null}
            {entry.notAsked && state === "success" ? <span className="tool-not-asked">{t("toolRow.notAsked")}</span> : null}
          </div>
        )}
        {entry.artifactReference ? (
          <div className="tool-reference" aria-label={t("toolRow.reference")}>
            <code>{entry.artifactReference}</code>
            {onAttachReference ? (
              <button type="button" onClick={() => onAttachReference(entry.artifactReference as string)}>
                {t("toolRow.attachReference")}
              </button>
            ) : null}
          </div>
        ) : null}
        {open ? (
          <div id={detailId} className="tool-detail" role="region" aria-label={t("toolRow.details").replace("{name}", entry.name)}>
            {hostRow?.reason ? <p className="tool-reason">{hostRow.reason}</p> : null}
            {input ? (
              <section className="tool-io">
                <h4 className="tool-io-label">{t("toolRow.input")}</h4>
                {input.kind === "rows" ? (
                  <dl className="tool-io-rows" role="group" aria-label={t("toolRow.input")} tabIndex={0}>
                    {input.rows.map(({ key, value, omitted }, index) => (
                      <div key={`${key}-${index}`} className="tool-io-row">
                        <dt>{key}</dt>
                        <dd>
                          {value}
                          {omitted > 0 ? <span className="tool-io-omitted">{t("toolInput.omitted").replace("{count}", String(omitted))}</span> : null}
                        </dd>
                      </div>
                    ))}
                  </dl>
                ) : (
                  <p className="tool-io-value" role="group" aria-label={t("toolRow.input")} tabIndex={0}>
                    {input.text}
                    {input.omitted > 0 ? <span className="tool-io-omitted">{t("toolInput.omitted").replace("{count}", String(input.omitted))}</span> : null}
                  </p>
                )}
              </section>
            ) : null}
            {showResult ? (
              <section className="tool-io">
                <h4 className="tool-io-label">{t("toolRow.result")}</h4>
                <p
                  className="tool-io-value"
                  data-empty={resultText !== undefined ? undefined : "true"}
                  {...(resultText !== undefined ? { role: "group", "aria-label": t("toolRow.result"), tabIndex: 0 } : {})}
                >
                  {resultText !== undefined ? resultText : t("toolRow.noResult")}
                </p>
              </section>
            ) : null}
            {!input && !finished ? <p className="tool-io-value">{t(state === "interrupted" ? "toolRow.noResult" : "toolRow.state.running")}</p> : null}
          </div>
        ) : null}
      </div>
    </>
  );
}
