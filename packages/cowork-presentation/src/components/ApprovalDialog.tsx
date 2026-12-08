import { useEffect, useRef } from "react";

import { dismissOnEscape, focusElement, restoreFocus } from "../focus";
import { useFocusTrap } from "../hooks/useFocusTrap";
import { useTranslation } from "../i18n/i18n";
import { describeToolInput } from "../toolInput";
import { toolConsequence } from "../vocabulary";

export type ApprovalDecision =
  | { allow: false }
  | { allow: true; scope: "once" | "session" };

export type ApprovalDialogProps = {
  toolName: string;
  /**
   * What the tool will be given: an object, or the runtime's one-line summary.
   * Listed above the buttons so the decision is made on the content, not the name.
   */
  input?: unknown;
  onDecide: (decision: ApprovalDecision) => void;
  /**
   * Offer "always allow this session". Default true. A host turns it off for a
   * tool whose answer is never remembered, so the dialog offers allow and deny only.
   */
  offerSessionScope?: boolean;
  /**
   * Which button holds focus when the dialog opens. Default "allow". A host sets
   * "deny" for a decision that must not be approved by pressing Enter on a fresh dialog.
   */
  initialFocus?: "allow" | "deny";
  /**
   * End the whole run instead of answering this request. A host passes it when the
   * dialog's backdrop hides the run's own cancel control; without it no "Stop run"
   * button is drawn, so a host that never passes it is unchanged. It is not a decision:
   * `onDecide` is not called.
   */
  onStopRun?: () => void;
  returnFocus?: HTMLElement | null;
  fallbackFocus?: HTMLElement | null;
  /**
   * Keep Tab and Shift+Tab inside the dialog. Default false, so a host that does not
   * ask is unchanged. Escape still denies and `initialFocus` still names the first focus.
   */
  trapFocus?: boolean;
};

const KEEP_OWN_ESCAPE_AND_FOCUS = { handleEscape: false, moveFocusOnOpen: false } as const;
const NO_CLOSE = () => undefined;

function OmittedNote({ count }: { count: number }) {
  const { t } = useTranslation();
  return (
    <span className="cowork-approval-input-omitted">
      {t("toolInput.omitted").replace("{count}", String(count))}
    </span>
  );
}

/** Transport-neutral approval dialog with an explicit safe Escape decision. */
export function ApprovalDialog({
  toolName,
  input,
  onDecide,
  offerSessionScope = true,
  initialFocus = "allow",
  onStopRun,
  returnFocus,
  fallbackFocus,
  trapFocus = false,
}: ApprovalDialogProps) {
  // Focus is restored by `decide`, and Escape and the first focus stay with this dialog.
  const trapRef = useFocusTrap<HTMLDivElement>(NO_CLOSE, trapFocus, false, KEEP_OWN_ESCAPE_AND_FOCUS);
  const allowRef = useRef<HTMLButtonElement>(null);
  const denyRef = useRef<HTMLButtonElement>(null);
  const { t } = useTranslation();
  const consequenceKey = toolConsequence(toolName);
  const inputView = describeToolInput(input);

  useEffect(() => {
    focusElement(initialFocus === "deny" ? denyRef.current : allowRef.current);
    // Only the focus at open matters; a later prop change must not steal focus.
  }, []);

  function decide(decision: ApprovalDecision) {
    onDecide(decision);
    restoreFocus(returnFocus, fallbackFocus);
  }

  return (
    <div className="modal-backdrop" onClick={() => decide({ allow: false })}>
      <div
        className="modal dialog cowork-dialog cowork-approval-dialog"
        data-testid="approval"
        role="dialog"
        aria-modal="true"
        aria-label={t("approval.label")}
        ref={trapRef}
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          dismissOnEscape(event, () => onDecide({ allow: false }), returnFocus, fallbackFocus);
        }}
      >
        {/* The tool's own name stays visible — someone who knows the runtime
            should not have to work out which tool this is — but it is no longer
            the whole question. */}
        <p className="cowork-approval-question">
          {t("approval.question")} <code>{toolName}</code>
          {t("approval.questionEnd")}
        </p>
        {consequenceKey && (
          <p className="cowork-approval-consequence">{t(consequenceKey)}</p>
        )}
        {inputView && (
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
        )}
        <div className="cowork-dialog-actions">
          <button ref={allowRef} type="button" onClick={() => decide({ allow: true, scope: "once" })}>
            {t("approval.allow")}
          </button>
          <button ref={denyRef} type="button" onClick={() => decide({ allow: false })}>
            {t("approval.deny")}
          </button>
          {offerSessionScope && (
            <button type="button" onClick={() => decide({ allow: true, scope: "session" })}>
              {t("approval.alwaysAllow")}
            </button>
          )}
          {onStopRun && (
            <button
              type="button"
              className="cowork-dialog-stop-run"
              data-testid="dialog-stop-run"
              onClick={() => {
                onStopRun();
                restoreFocus(returnFocus, fallbackFocus);
              }}
            >
              {t("dialog.stopRun")}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
