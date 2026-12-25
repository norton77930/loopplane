import {
  COMPOSER_MAX_HEIGHT,
  growTextarea,
  shouldSubmitOnKey,
} from "@loopplane/cowork-presentation";
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { useTranslation } from "../i18n/i18n";
import { CommandPalette, commandToken, matchCommands, type PaletteCommand } from "./CommandPalette";
import { SendIcon, StopIcon } from "./icons/Icons";

// A sticky composer (FR-012): a textarea that grows and disables sending while a run is in flight.
// `extras` hosts the composer controls (model selector + attachments, 028). A command palette (029)
// opens on a leading `/` or a trailing `@<query>`.
interface Props {
  disabled: boolean;
  /** The conversation can take no more messages: the whole surface reads as unavailable. */
  unavailable?: boolean;
  sendDisabled?: boolean;
  /** A run is going: Stop takes the place of Send. */
  running?: boolean;
  onStop?: () => void;
  onSend: (text: string) => void;
  value?: string;
  onValueChange?: (value: string) => void;
  /** Each new number puts the focus in the box; absent, it is left where it is. */
  focusToken?: number;
  placeholder?: string;
  /** What sending does here, on top of the box for as long as it is true. */
  note?: string;
  /** The composer is not drawn: it is measured again once it is. */
  hidden?: boolean;
  extras?: ReactNode;
  commands?: PaletteCommand[];
  loadMentions?: (query: string) => Promise<string[]>;
  onCommand?: (id: string) => void;
}

const MAX_HEIGHT = COMPOSER_MAX_HEIGHT;

export function Composer({
  disabled,
  unavailable = false,
  sendDisabled = false,
  running = false,
  onStop,
  onSend,
  value: controlledValue,
  onValueChange,
  focusToken,
  placeholder,
  note,
  hidden = false,
  extras,
  commands = [],
  loadMentions,
  onCommand,
}: Props) {
  const { t } = useTranslation();
  const [internalValue, setInternalValue] = useState("");
  // A `/command` the web app cannot do: it is not sent, and the composer says so until the text changes.
  const [unavailableCommand, setUnavailableCommand] = useState<string | null>(null);
  const value = controlledValue ?? internalValue;
  const ref = useRef<HTMLTextAreaElement>(null);
  const noteId = useId();

  function setValue(next: string | ((current: string) => string)) {
    const resolved = typeof next === "function" ? next(value) : next;
    setUnavailableCommand(null);
    if (controlledValue === undefined) setInternalValue(resolved);
    onValueChange?.(resolved);
  }

  useEffect(() => {
    if (focusToken !== undefined) ref.current?.focus();
  }, [focusToken]);

  // Whoever wrote the text: a message that did not go comes back whole.
  useLayoutEffect(() => {
    if (!hidden) growTextarea(ref.current, MAX_HEIGHT);
  }, [value, hidden]);

  function submit() {
    const text = value.trim();
    if (!text || disabled || sendDisabled) return;
    // A message that is a command is never chat text: run it here, or say it is not available.
    const token = commandToken(text);
    if (token) {
      const [command] = matchCommands(commands, token);
      if (command) {
        runCommand(command.id);
      } else {
        setUnavailableCommand(text);
      }
      return;
    }
    onSend(text);
    setValue("");
  }

  function insertMention(name: string) {
    setValue((current) => current.replace(/@(\w*)$/, `@${name} `));
    ref.current?.focus();
  }

  function runCommand(id: string) {
    setValue("");
    onCommand?.(id);
  }

  return (
    <div className="composer-area">
      <div className="composer-surface" data-unavailable={unavailable ? "true" : undefined}>
        {note ? <p id={noteId} className="composer-note">{note}</p> : null}
        <CommandPalette
          text={value}
          commands={commands}
          loadMentions={loadMentions ?? (async () => [])}
          onRunCommand={runCommand}
          onInsertMention={insertMention}
        />
        {unavailableCommand ? (
          <p className="composer-notice" role="status">
            {t("composer.commandUnavailable").replace("{command}", unavailableCommand)}
          </p>
        ) : null}
        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <textarea
            ref={ref}
            aria-label={t("composer.promptLabel")}
            rows={1}
            value={value}
            disabled={disabled}
            placeholder={placeholder ?? t("composer.placeholder")}
            aria-describedby={note ? noteId : undefined}
            onChange={(event) => setValue(event.target.value)}
            onKeyDown={(event) => {
              // Not a bare `Enter && !shiftKey`: Chinese, Japanese and Korean
              // input methods use Enter to accept a candidate, and sending there
              // fires off a half-finished word.
              if (!shouldSubmitOnKey(event)) return;
              event.preventDefault();
              submit();
            }}
          />
          {running && onStop ? (
            <button type="button" className="danger composer-stop" onClick={onStop}>
              <StopIcon width={14} height={14} />
              <span>{t("composer.stop")}</span>
            </button>
          ) : (
            <button
              type="submit"
              className="primary composer-send"
              disabled={disabled || sendDisabled || !value.trim()}
            >
              <SendIcon />
              <span className="button-label">{t("composer.send")}</span>
            </button>
          )}
        </form>
        {extras ? <div className="composer-extras">{extras}</div> : null}
      </div>
    </div>
  );
}
