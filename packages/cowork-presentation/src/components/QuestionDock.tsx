import { useId, useLayoutEffect, useRef, useState } from "react";

import { useAnnouncement, useDockFocus } from "../hooks/useDockFocus";
import { useTranslation } from "../i18n/i18n";
import { StateGlyph } from "./StateMark";

export type QuestionDockProps = {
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
   * End the whole run instead of answering. Without it no "Stop run" button is drawn.
   * It is neither an answer nor a close: `onAnswer` and `onClose` are not called.
   */
  onStopRun?: () => void;
  /** Where focus goes once answered, when not where it was before the block appeared. */
  returnFocus?: HTMLElement | null;
  fallbackFocus?: HTMLElement | null;
};

/**
 * A question from the agent, in the same docked block as an approval: at the top of the
 * activity column, announced when it arrives, answerable with the keyboard alone.
 */
export function QuestionDock({
  prompt,
  options,
  multiple = true,
  onAnswer,
  onClose,
  onStopRun,
  returnFocus,
  fallbackFocus,
}: QuestionDockProps) {
  const { t } = useTranslation();
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const promptRef = useRef<HTMLParagraphElement>(null);
  const [scrolls, setScrolls] = useState(false);
  // A question too long for its place scrolls inside it, and then has to be reachable by keyboard.
  useLayoutEffect(() => {
    const element = promptRef.current;
    if (!element) return undefined;
    const measure = () => setScrolls(element.scrollHeight > element.clientHeight);
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [prompt]);
  const hintId = useId();
  const answerId = useId();
  const hasOptions = options.length > 0;
  const answers = hasOptions ? selected : text.trim() ? [text] : [];
  // The first answer control takes focus: nothing is sent until the person sends it.
  const { ref, giveBack } = useDockFocus<HTMLFormElement>({
    returnFocus,
    fallbackFocus,
    firstFocus: (block) => block.querySelector<HTMLElement>(".dock-options input, .dock-field input"),
  });
  const said = useAnnouncement(t("dock.announce").replace("{label}", t("question.label")).replace("{text}", prompt));

  function close() {
    onClose?.();
    giveBack();
  }

  function submit() {
    if (answers.length === 0) return;
    onAnswer(answers);
    giveBack();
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
    <form
      className="dock dock-question"
      data-testid="question"
      role="group"
      aria-label={t("question.label")}
      tabIndex={-1}
      ref={ref}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        close();
      }}
    >
      <div className="dock-live" role="status" aria-live="polite" aria-atomic="true">
        {said}
      </div>
      <div className="dock-head">
        <span className="dock-label">{t("question.label")}</span>
      </div>
      <div className="dock-body">
        <p className="dock-prompt" ref={promptRef} tabIndex={scrolls ? 0 : undefined}>{prompt}</p>
        {hasOptions ? (
          <>
            <p className="cowork-question-hint" id={hintId}>
              {t(multiple ? "question.hintMany" : "question.hintOne")}
            </p>
            <div
              className="dock-options"
              role={multiple ? "group" : "radiogroup"}
              aria-labelledby={hintId}
            >
              {options.map((option) => (
                <label key={option}>
                  <input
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
          <div className="dock-field">
            <label htmlFor={answerId}>{t("question.answer")}</label>
            <input
              id={answerId}
              type="text"
              placeholder={t("question.answerPlaceholder")}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </div>
        )}
        <div className="dock-actions">
          <button type="submit" className="dock-allow" disabled={answers.length === 0}>
            {t("question.send")}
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
    </form>
  );
}
