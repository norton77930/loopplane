import { useEffect, useId, useRef, useState } from "react";

import { dismissOnEscape, focusElement, restoreFocus } from "../focus";
import { useFocusTrap } from "../hooks/useFocusTrap";
import { useTranslation } from "../i18n/i18n";

export type QuestionDialogProps = {
  prompt: string;
  options: string[];
  /**
   * Whether more than one option may be chosen. The question event does not say,
   * and the runtime accepts a list of answers, so the default is that several may.
   * A host that knows only one is allowed passes `false` and gets radio buttons.
   */
  multiple?: boolean;
  onAnswer: (answers: string[]) => void;
  onClose?: () => void;
  /**
   * End the whole run instead of answering. Passed by a host whose backdrop hides the
   * run's own cancel control; without it no "Stop run" button is drawn. It is neither an
   * answer nor a close: `onAnswer` and `onClose` are not called.
   */
  onStopRun?: () => void;
  returnFocus?: HTMLElement | null;
  fallbackFocus?: HTMLElement | null;
  /**
   * Keep Tab and Shift+Tab inside the dialog. Default false, so a host that does not
   * ask is unchanged. Escape still closes and the first focus is still the first answer control.
   */
  trapFocus?: boolean;
};

const KEEP_OWN_ESCAPE_AND_FOCUS = { handleEscape: false, moveFocusOnOpen: false } as const;
const NO_CLOSE = () => undefined;

/** Transport-neutral question dialog with keyboard dismissal and focus return. */
export function QuestionDialog({
  prompt,
  options,
  multiple = true,
  onAnswer,
  onClose,
  onStopRun,
  returnFocus,
  fallbackFocus,
  trapFocus = false,
}: QuestionDialogProps) {
  // Focus is restored by `close` and `submit`, and Escape and the first focus stay with this dialog.
  const trapRef = useFocusTrap<HTMLFormElement>(NO_CLOSE, trapFocus, false, KEEP_OWN_ESCAPE_AND_FOCUS);
  const { t } = useTranslation();
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const hintId = useId();
  const answerId = useId();
  const hasOptions = options.length > 0;
  const answers = hasOptions ? selected : text.trim() ? [text] : [];

  useEffect(() => {
    focusElement(inputRef.current);
  }, []);

  function close() {
    onClose?.();
    restoreFocus(returnFocus, fallbackFocus);
  }

  function submit() {
    if (answers.length === 0) return;
    onAnswer(answers);
    restoreFocus(returnFocus, fallbackFocus);
  }

  function toggle(option: string) {
    setSelected((current) => {
      if (!multiple) return [option];
      return current.includes(option)
        ? current.filter((candidate) => candidate !== option)
        : [...current, option];
    });
  }

  return (
    <div className="modal-backdrop" onClick={close}>
      <form
        className="modal dialog cowork-dialog cowork-question-dialog"
        data-testid="question"
        role="dialog"
        aria-modal="true"
        aria-label={t("question.label")}
        ref={trapRef}
        onClick={(event) => event.stopPropagation()}
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
        onKeyDown={(event) => {
          dismissOnEscape(event, close, returnFocus, fallbackFocus);
        }}
      >
        <p>{prompt}</p>
        {hasOptions ? (
          <>
            <p className="cowork-question-hint" id={hintId}>
              {t(multiple ? "question.hintMany" : "question.hintOne")}
            </p>
            <div
              className="cowork-dialog-options"
              role={multiple ? "group" : "radiogroup"}
              aria-labelledby={hintId}
            >
              {options.map((option, index) => (
                <label key={option}>
                  <input
                    ref={index === 0 ? inputRef : undefined}
                    type={multiple ? "checkbox" : "radio"}
                    name={multiple ? undefined : hintId}
                    checked={selected.includes(option)}
                    onChange={() => toggle(option)}
                  />
                  {option}
                </label>
              ))}
            </div>
          </>
        ) : (
          <div className="cowork-question-field">
            <label htmlFor={answerId}>{t("question.answer")}</label>
            <input
              id={answerId}
              ref={inputRef}
              type="text"
              placeholder={t("question.answerPlaceholder")}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </div>
        )}
        <div className="cowork-dialog-actions">
          <button type="submit" disabled={answers.length === 0}>
            {t("question.send")}
          </button>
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
      </form>
    </div>
  );
}
