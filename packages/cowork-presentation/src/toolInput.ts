/**
 * How a tool's input is shown to a person: as a key/value list when it has
 * keys, otherwise as one block of text.
 *
 * The approval event carries the input as a one-line summary the runtime builds
 * as `key=value, key=value` (Python `repr` of each value), not as an object, so
 * a plain object, a JSON object in a string and that summary all read as rows.
 * Anything that does not parse is shown whole rather than guessed at.
 *
 * Nothing is cut silently: every key and every value is kept in full. Only a
 * value past MAX_VALUE_CHARS (a safety cap for the page, not for reading) is
 * shortened, and then `omitted` says how many characters were left out so the
 * view can state it in words.
 */

/** One key and its value; `omitted` is the number of characters of the value not kept. */
export type ToolInputRow = { key: string; value: string; omitted: number };

export type ToolInputView =
  | { kind: "rows"; rows: ToolInputRow[] }
  | { kind: "text"; text: string; omitted: number };

/** Safety cap on a single value; far above anything a person reads before deciding. */
export const MAX_VALUE_CHARS = 20_000;

function capped(value: string): { value: string; omitted: number } {
  return value.length > MAX_VALUE_CHARS
    ? { value: value.slice(0, MAX_VALUE_CHARS), omitted: value.length - MAX_VALUE_CHARS }
    : { value, omitted: 0 };
}

function row(key: string, value: string): ToolInputRow {
  return { key, ...capped(value) };
}

export function describeToolInput(input: unknown): ToolInputView | null {
  if (input === undefined || input === null) return null;
  if (typeof input === "string") {
    const text = input.trim();
    if (!text) return null;
    const json = parseJsonObject(text);
    if (json) return rowsOf(json);
    const pairs = parseKeyValueSummary(text);
    return pairs ? { kind: "rows", rows: pairs } : textOf(text);
  }
  if (isPlainObject(input)) return rowsOf(input);
  return textOf(stringify(input));
}

function textOf(text: string): ToolInputView {
  const { value, omitted } = capped(text);
  return { kind: "text", text: value, omitted };
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function rowsOf(object: Record<string, unknown>): ToolInputView | null {
  const rows = Object.entries(object).map(([key, value]) => row(key, stringify(value)));
  return rows.length > 0 ? { kind: "rows", rows } : null;
}

function stringify(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}

function parseJsonObject(text: string): Record<string, unknown> | null {
  if (!text.startsWith("{")) return null;
  try {
    const parsed: unknown = JSON.parse(text);
    return isPlainObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

const KEY_START = /^([A-Za-z_][\w.-]*)=/;
const NEXT_PAIR = /^,\s+[A-Za-z_][\w.-]*=/;

/** `a='x', b=3` -> [["a","x"],["b","3"]]; null when the text is not that shape. */
function parseKeyValueSummary(text: string): ToolInputRow[] | null {
  const pairs: ToolInputRow[] = [];
  let index = 0;
  while (index < text.length) {
    const key = KEY_START.exec(text.slice(index));
    if (!key) return null;
    index += key[0].length;
    const start = index;
    let depth = 0;
    let quote: string | null = null;
    for (; index < text.length; index++) {
      const char = text[index]!;
      if (quote) {
        if (char === "\\") index++;
        else if (char === quote) quote = null;
      } else if (char === "'" || char === '"') quote = char;
      else if ("([{".includes(char)) depth++;
      else if (")]}".includes(char)) depth--;
      else if (char === "," && depth <= 0 && NEXT_PAIR.test(text.slice(index))) break;
    }
    pairs.push(row(key[1]!, unquote(text.slice(start, index).trim())));
    if (index < text.length) {
      index++;
      while (text[index] === " ") index++;
    }
  }
  return pairs.length > 0 ? pairs : null;
}

function unquote(value: string): string {
  const quote = value[0];
  if ((quote !== "'" && quote !== '"') || value.length < 2) return value;
  if (value[value.length - 1] !== quote) return value.slice(1);
  return value
    .slice(1, -1)
    .replace(/\\(['"\\])/g, "$1")
    .replace(/\\n/g, "\n");
}
