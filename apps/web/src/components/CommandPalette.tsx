import { useEffect, useState } from "react";

import { useTranslation } from "../i18n/i18n";

// A composer command palette (029, FR-006/007): a leading `/` lists frontend-doable commands; a
// trailing `@<query>` autocompletes skill/tool mentions from the unit-027 inspection data.
// Backend-semantic commands are never passed in, so they are never offered.
export interface PaletteCommand {
  id: string;
  label: string;
  /** What the command does. When absent, `command.<id>.description` in the vocabulary is used if it exists. */
  description?: string;
}

interface Props {
  text: string;
  commands: PaletteCommand[];
  loadMentions: (query: string) => Promise<string[]>;
  onRunCommand: (id: string) => void;
  onInsertMention: (name: string) => void;
}

function parse(text: string): { mode: "slash" | "mention" | "none"; query: string } {
  if (text.startsWith("/") && !text.includes(" ")) {
    return { mode: "slash", query: text.slice(1) };
  }
  const mention = text.match(/(?:^|\s)@(\w*)$/);
  if (mention) return { mode: "mention", query: mention[1] };
  return { mode: "none", query: "" };
}

/** The commands the palette lists for what follows a leading `/`; Enter acts on the same ones. */
export function matchCommands(commands: PaletteCommand[], query: string): PaletteCommand[] {
  const lower = query.toLowerCase();
  return commands.filter(
    (command) => command.id.includes(lower) || command.label.toLowerCase().includes(lower),
  );
}

/**
 * The command a whole message names, or null when it is ordinary text. A message is a command
 * only when it is a single `/word` (letters, digits, `_` and `-`): no space and no second
 * slash. A path (`/usr/bin`) or a slash followed by a sentence is a message.
 */
export function commandToken(text: string): string | null {
  const match = text.trim().match(/^\/([A-Za-z][\w-]*)$/);
  return match ? match[1] : null;
}

export function CommandPalette({
  text,
  commands,
  loadMentions,
  onRunCommand,
  onInsertMention,
}: Props) {
  const { t } = useTranslation();
  const { mode, query } = parse(text);
  const [mentions, setMentions] = useState<string[]>([]);

  useEffect(() => {
    if (mode !== "mention") return;
    let live = true;
    void loadMentions(query)
      .then((result) => live && setMentions(result))
      .catch(() => live && setMentions([]));
    return () => {
      live = false;
    };
  }, [mode, query, loadMentions]);

  if (mode === "none") return null;

  function describe(command: PaletteCommand): string | undefined {
    if (command.description) return command.description;
    const key = `command.${command.id}.description`;
    const text = t(key);
    return text === key ? undefined : text;
  }

  if (mode === "slash") {
    const matches = matchCommands(commands, query);
    if (matches.length === 0) return null;
    return (
      <ul className="palette" role="listbox" aria-label={t("palette.commands")}>
        {matches.map((command) => {
          const description = describe(command);
          const descriptionId = `palette-description-${command.id}`;
          return (
            <li key={command.id}>
              <button
                type="button"
                aria-describedby={description ? descriptionId : undefined}
                onClick={() => onRunCommand(command.id)}
              >
                {command.label}
              </button>
              {description ? (
                <span className="palette-description" id={descriptionId}>
                  {description}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
    );
  }

  if (mentions.length === 0) return null;
  return (
    <ul className="palette" role="listbox" aria-label={t("palette.mentions")}>
      {mentions.map((name) => (
        <li key={name}>
          <button type="button" onClick={() => onInsertMention(name)}>
            @{name}
          </button>
        </li>
      ))}
    </ul>
  );
}
