/**
 * What the activity column is given of the conversation (#62).
 *
 * The shared column draws a tool entry from its record as it stands. Two things in a record are
 * for the runtime, not for a person: the artifact reference a read leaves (a content hash the
 * desktop cannot attach or open), and the input of the question tool, which is the question
 * list as JSON. The column gets a copy without the first and with the second as the question
 * itself; the conversation's own state is not changed.
 */

import type { ChatState, ConversationEntry } from "@web/state/chat";

type ToolEntry = Extract<ConversationEntry, { kind: "tool" }>;

/** The question tool's input as the question and its options in words; null when it is not that shape. */
function askedInput(input: unknown): Record<string, unknown> | null {
  const questions = (input as { questions?: unknown } | null | undefined)?.questions;
  if (!Array.isArray(questions) || questions.length === 0) return null;
  const texts: string[] = [];
  const options: string[] = [];
  for (const question of questions) {
    const { text, options: choices } = (question ?? {}) as { text?: unknown; options?: unknown };
    if (typeof text !== "string" || !text.trim()) return null;
    texts.push(text.trim());
    if (Array.isArray(choices)) {
      const words = choices.filter((choice): choice is string => typeof choice === "string");
      if (words.length > 0) options.push(words.join(", "));
    }
  }
  return {
    question: texts.join("\n"),
    ...(options.length > 0 ? { options: options.join(" | ") } : {}),
  };
}

function presentTool(entry: ToolEntry): ToolEntry {
  let next: ToolEntry = entry;
  if (next.artifactReference !== undefined) {
    const { artifactReference: _reference, ...rest } = next;
    next = rest;
  }
  if (next.name === "ask_user") {
    const input = askedInput(next.input);
    if (input) next = { ...next, input };
  }
  return next;
}

export function presentActivityChat(chat: ChatState): ChatState {
  return {
    ...chat,
    entries: chat.entries.map((entry) => (entry.kind === "tool" ? presentTool(entry) : entry)),
  };
}
