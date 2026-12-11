/**
 * The file and the change an approval asks about, read from the tool's input so the
 * person decides on the change itself and not on the tool's name.
 *
 * Only the two file tools carry one: an edit (`path`, `old_string`, `new_string`) reads as
 * the removed lines then the added lines, a write (`path`, `content`) as a file of added
 * lines. Any other input has no change; the approval lists it as rows instead.
 */

import { describeToolInput } from "./toolInput";

export type ChangeLine = { kind: "add" | "remove"; text: string };

export type ApprovalChange = {
  path: string;
  lines: ChangeLine[];
  added: number;
  removed: number;
};

function linesOf(text: string): string[] {
  if (text === "") return [];
  const lines = text.split(/\r?\n/);
  // A newline that ends the text does not start another line.
  if (lines[lines.length - 1] === "") lines.pop();
  return lines;
}

export function describeChange(input: unknown): ApprovalChange | null {
  const view = describeToolInput(input);
  if (!view || view.kind !== "rows") return null;
  const field = (key: string) => view.rows.find((row) => row.key === key);
  const path = field("path");
  const content = field("content");
  const oldText = field("old_string");
  const newText = field("new_string");
  const parts = oldText && newText ? [oldText, newText] : content ? [content] : null;
  if (!path || !path.value || path.omitted > 0 || !parts) return null;
  // A value cut for size would show as a shorter change than the one being approved.
  if (parts.some((part) => part.omitted > 0)) return null;

  const lines: ChangeLine[] = [];
  if (oldText && newText) {
    for (const text of linesOf(oldText.value)) lines.push({ kind: "remove", text });
    for (const text of linesOf(newText.value)) lines.push({ kind: "add", text });
  } else if (content) {
    for (const text of linesOf(content.value)) lines.push({ kind: "add", text });
  }
  const removed = lines.filter((line) => line.kind === "remove").length;
  return { path: path.value, lines, added: lines.length - removed, removed };
}
