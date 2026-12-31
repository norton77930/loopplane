import { Fragment, useLayoutEffect, useRef, useState } from "react";

import { describeChange } from "../approvalChange";
import { useAnnouncement, useDockFocus } from "../hooks/useDockFocus";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { clock, useNow } from "../hooks/useNow";
import { useTranslation } from "../i18n/i18n";
import { describeToolInput } from "../toolInput";
import { toolConsequence } from "../vocabulary";
import { StateGlyph } from "./StateMark";

/** Where a long file path is one line cut at its start. Keep in step with the stylesheet. */
const SHORT_PATH_QUERY = "(max-width: 899px) and (max-height: 720px)";

export type ApprovalDecision =
  | { allow: false }
  | { allow: true; scope: "once" | "session" };

export type ApprovalDockProps = {
  toolName: string;
  /**
   * What the tool will be given: an object, or the runtime's one-line summary. A file edit or
   * write shows as the file and its change; anything else is listed above the buttons, so the
   * decision is made on the content, not the name.
   */
  input?: unknown;
  onDecide: (decision: ApprovalDecision) => void;
  /** When the request arrived (ms): the block says how long it has waited. Absent, it says nothing of it. */
  askedAt?: number;
  /**
   * Offer "Allow for this conversation". Default true. A host turns it off for a tool whose
   * answer is never remembered, so the block offers allow and deny only.
   */
  offerSessionScope?: boolean;
  /**
   * The request can speak of no longer asking for file changes (ADR 0031). `offered`: an
   * unticked box that turns allowing into allowing for the conversation; not offered: the line
   * that says this file asks every time. Absent: neither. `request` names the request, so the
   * box starts unticked on each one.
   */
  sessionGrant?: { request: string; offered: boolean; folder?: string };
  /**
   * What holds focus when the block appears. Default "block": the block itself, so a key still
   * being typed into the composer (Space, Enter) cannot press a button. A host may name the
   * button instead; a decision that must not be approved by a stray Enter names "deny".
   */
  initialFocus?: "block" | "allow" | "deny";
  /**
   * End the whole run instead of answering this request. Without it no "Stop run" button is
   * drawn. It is not a decision: `onDecide` is not called.
   */
  onStopRun?: () => void;
  /** Where focus goes once answered, when not where it was before the block appeared. */
  returnFocus?: HTMLElement | null;
  fallbackFocus?: HTMLElement | null;
};

function OmittedNote({ count }: { count: number }) {
  const { t } = useTranslation();
  return (
    <span className="cowork-approval-input-omitted">
      {t("toolInput.omitted").replace("{count}", String(count))}
    </span>
  );
}

/**
 * The file a change is for. Where the window cuts the path short it is a button that shows the
 * whole of it, closed again for each new request; a path that fits is plain text.
 */
function FilePath({ path, request }: { path: string; request: unknown }) {
  const short = useMediaQuery(SHORT_PATH_QUERY);
  const ref = useRef<HTMLSpanElement>(null);
  const [cut, setCut] = useState(false);
  // The request whose path was opened: another request's input is another object.
  const [openedFor, setOpenedFor] = useState<{ request: unknown } | null>(null);
  const open = openedFor !== null && openedFor.request === request;

  useLayoutEffect(() => {
    const box = ref.current;
    // Open, it is wrapped and there is nothing to measure: it stays a button.
    if (!box || open) return undefined;
    const measure = () => {
      const text = box.querySelector(".dock-path-text");
      if (text) setCut(text.scrollWidth > text.clientWidth);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [path, short, open]);

  // Left to right inside, so a narrow window can shorten the path from its start.
  const text = (
    <span className="dock-path-text" title={path}>
      <bdi dir="ltr">{path}</bdi>
    </span>
  );
  return (
    <span className="dock-v" ref={ref}>
      {short && (cut || open) ? (
        <button type="button" className="dock-path" aria-expanded={open} onClick={() => setOpenedFor(open ? null : { request })}>
          <span className="caret" aria-hidden="true">▸</span>
          {text}
        </button>
      ) : (
        text
      )}
    </span>
  );
}

/** How long the request has waited. It is outside the block's live region: a count is not read out each second. */
function Waited({ since }: { since: number }) {
  const { t } = useTranslation();
  const waited = useNow(true) - since;
  if (waited < 1000) return null;
  return <span className="dock-waited">{t("approval.waited").replace("{time}", clock(waited))}</span>;
}

/**
 * An approval waiting for the person, docked at the top of the activity column. It does not
 * cover the conversation: the transcript stays readable and scrollable while it waits.
 */
export function ApprovalDock({
  toolName,
  input,
  onDecide,
  askedAt,
  offerSessionScope = true,
  sessionGrant,
  initialFocus = "block",
  onStopRun,
  returnFocus,
  fallbackFocus,
}: ApprovalDockProps) {
  const { t } = useTranslation();
  const allowRef = useRef<HTMLButtonElement>(null);
  const denyRef = useRef<HTMLButtonElement>(null);
  const { ref, giveBack } = useDockFocus<HTMLElement>({
    returnFocus,
    fallbackFocus,
    firstFocus: () =>
      initialFocus === "deny" ? denyRef.current : initialFocus === "allow" ? allowRef.current : null,
  });
  // The request the box was ticked for: another request starts unticked.
  const [tickedFor, setTickedFor] = useState<string | null>(null);
  const ticked = sessionGrant?.offered === true && tickedFor === sessionGrant.request;
  const consequenceKey = toolConsequence(toolName);
  const change = describeChange(input);
  const inputView = change ? null : describeToolInput(input);
  const said = useAnnouncement(
    t("dock.announce")
      .replace("{label}", t("approval.label"))
      .replace("{text}", `${t("approval.question")} ${toolName}${t("approval.questionEnd")}`),
  );

  function decide(decision: ApprovalDecision) {
    onDecide(decision);
    giveBack();
  }

  return (
    <section
      className="dock dock-approval"
      data-testid="approval"
      role="group"
      aria-label={t("approval.label")}
      tabIndex={-1}
      ref={ref}
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        decide({ allow: false });
      }}
    >
      <div className="dock-live" role="status" aria-live="polite" aria-atomic="true">
        {said}
      </div>
      {/* The tool's own name stays visible: someone who knows the runtime should not have to
          work out which tool this is. */}
      <div className="dock-head">
        <code className="dock-tool">{toolName}</code>
        {consequenceKey ? <span>{t(consequenceKey)}</span> : null}
        {askedAt !== undefined ? <Waited since={askedAt} /> : null}
      </div>
      <div className="dock-body">
        {change ? (
          <>
            <div className="dock-file">
              <span className="dock-k">{t("approval.file")}</span>
              <FilePath path={change.path} request={input} />
              <span className="dock-chg">
                {t("approval.change")
                  .replace("{added}", String(change.added))
                  .replace("{removed}", String(change.removed))}
              </span>
            </div>
            <div className="dock-diff" role="group" aria-label={t("approval.changeLabel")} tabIndex={0}>
              {change.lines.map((line, index) => (
                <div key={index} data-kind={line.kind}>
                  {line.kind === "add" ? "+ " : "- "}
                  {line.text}
                </div>
              ))}
            </div>
          </>
        ) : inputView ? (
          <div className="cowork-approval-input" role="group" aria-label={t("approval.input")} tabIndex={0}>
            {inputView.kind === "rows" ? (
              <dl>
                {inputView.rows.map(({ key, value, omitted }, index) => (
                  <div key={`${key}-${index}`} className="cowork-approval-input-row">
                    <dt>{key}</dt>
                    <dd>
                      {value}
                      {omitted > 0 && <OmittedNote count={omitted} />}
                    </dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p>
                {inputView.text}
                {inputView.omitted > 0 && <OmittedNote count={inputView.omitted} />}
              </p>
            )}
          </div>
        ) : null}
        {sessionGrant?.offered === false ? (
          <p className="dock-guard">
            <b>{t("approval.fileAlwaysAsks")}</b>
            {/* English sentences are spaced; Chinese ones are not. */}
            {t("approval.fileAlwaysAsks").endsWith(".") ? " " : ""}
            {t("approval.fileAlwaysAsksWhy")}
          </p>
        ) : null}
        {sessionGrant?.offered ? (
          <label className="dock-session-grant">
            <input type="checkbox" checked={ticked} onChange={(event) => setTickedFor(event.target.checked ? sessionGrant.request : null)} />
            <span>
              {sessionGrant.folder
                ? // The folder's name stands out: it is how far the answer reaches.
                  t("approval.sessionFiles")
                    .split("{folder}")
                    .map((words, index) => (
                      <Fragment key={index}>
                        {index > 0 ? <b>{sessionGrant.folder}</b> : null}
                        {words}
                      </Fragment>
                    ))
                : t("approval.sessionFilesNoFolder")}
              <small>{t("approval.sessionFilesNote")}</small>
            </span>
          </label>
        ) : null}
        <div className="dock-actions">
          <button ref={allowRef} type="button" className="dock-allow" onClick={() => decide({ allow: true, scope: ticked ? "session" : "once" })}>
            {t(ticked ? "approval.allowAndStopAsking" : "approval.allow")}
          </button>
          {offerSessionScope && (
            <button type="button" className="dock-allow-session" onClick={() => decide({ allow: true, scope: "session" })}>
              {t("approval.alwaysAllow")}
            </button>
          )}
          <button ref={denyRef} type="button" className="dock-deny" onClick={() => decide({ allow: false })}>
            {t("approval.deny")}
          </button>
          {onStopRun && (
            <button
              type="button"
              className="dock-stop"
              onClick={() => {
                onStopRun();
                giveBack();
              }}
            >
              <StateGlyph state="stopped" size={13} />
              {t("dialog.stopRun")}
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
