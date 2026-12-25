import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MessageList } from "../components/MessageList";
import { PresentationI18nProvider } from "../i18n/i18n";
import type { ConversationEntry, PastEnding } from "../state/chat";
import { forkable, recordedMessages, recordedPosition, shownPosition, type RecordedMessage } from "../state/forking";

const AT = new Date(2026, 11, 18, 9, 12).getTime();

/** A message sent here; `over` without anything after it is one that may never have arrived. */
const sent = (text: string, over?: true): ConversationEntry => ({ kind: "user", text, ...(over ? { over } : {}) });
const reply = (text = "ok"): ConversationEntry => ({ kind: "assistant", text });
const ended: ConversationEntry = { kind: "terminated", reason: "natural-completion", turns: 1 };
const blocked: ConversationEntry = { kind: "terminated", reason: "cancelled", turns: 0, cause: "prompt-blocked" };
const past = (ending: PastEnding): ConversationEntry => ({ kind: "past-ending", ending, replied: true });
const asked = (position: number, text: string): RecordedMessage => ({ position, role: "user", text });

describe("the messages a conversation can be forked at", () => {
  const offered = (entries: ConversationEntry[]) => forkable(entries).flatMap((can, index) => (can ? [index] : []));

  it("are the person's and the replies of every run that is over", () => {
    const tool: ConversationEntry = { kind: "tool", callId: "c", name: "grep" };
    expect(offered([sent("one"), { kind: "reasoning", text: "hm" }, tool, reply(), ended, sent("two", true), reply()])).toEqual([0, 3, 5, 6]);
  });

  it("are not those of a last run that still goes on", () => {
    expect(offered([sent("one"), reply(), ended, sent("two"), reply()])).toEqual([0, 1]);
  });

  it.each(["cut-off", "not-over"] as const)("are not those of a last run that the records show as %s, until a message follows it", (ending) => {
    const entries = [sent("one"), reply(), past(ending)];
    expect(offered(entries)).toEqual([]);
    expect(offered([...entries, sent("two")])).toEqual([0, 1]);
  });

  it.each(["stopped", "failed", "limited"] as const)("are those of a last run that %s", (ending) => {
    expect(offered([sent("one"), reply(), past(ending)])).toEqual([0, 1]);
  });

  it("are never those of a run whose prompt was blocked", () => {
    expect(offered([sent("one"), blocked, sent("two"), reply(), ended])).toEqual([2, 3]);
  });

  it("are not a message of which nothing shows that it arrived; one with a number did", () => {
    expect(offered([sent("one", true), sent("two"), reply(), ended, sent("three", true)])).toEqual([1, 2]);
    expect(offered([{ kind: "user", text: "one", position: 2, over: true }])).toEqual([0]);
  });
});

describe("the number that a message is shown with", () => {
  const entries: ConversationEntry[] = [
    { kind: "user", text: "one", position: 2 },
    { kind: "assistant", text: "a", position: 5 },
    reply("written while this was open"),
    sent("two"),
    reply(),
  ];

  it("is its own, or else that of its run's message", () => {
    expect([0, 1, 2].map((index) => shownPosition(entries, index))).toEqual([2, 5, 2]);
    expect([3, 4, 9].map((index) => shownPosition(entries, index))).toEqual([undefined, undefined, undefined]);
  });
});

describe("the number of a message that was sent here, by what the records say now", () => {
  const find = (entries: ConversationEntry[], records: RecordedMessage[]) =>
    entries.map((_, index) => recordedPosition(entries, index, records));

  it("is that of its run's message, also for a reply", () => {
    const records = [asked(2, "one"), { position: 3, role: "assistant", text: "two" }, asked(5, "two")];
    expect(find([sent("one"), reply(), ended, sent("two"), reply(), ended], records)).toEqual([2, 2, 2, 5, 5, 5]);
  });

  it("is looked for only after what was read", () => {
    const entries: ConversationEntry[] = [{ kind: "user", text: "again", position: 2 }, { kind: "assistant", text: "a", position: 3 }, sent("again"), reply(), ended];
    expect(recordedPosition(entries, 2, [asked(2, "again"), asked(5, "again")])).toBe(5);
    expect(recordedPosition(entries, 2, [asked(2, "again")])).toBeUndefined();
  });

  it("tells two equal prompts apart, also with a blocked one between them", () => {
    expect(find([sent("go"), reply(), ended, sent("go"), blocked, sent("go"), reply(), ended], [asked(2, "go"), asked(6, "go")])).toEqual([
      2, 2, 2, undefined, undefined, 6, 6, 6,
    ]);
  });

  it("holds for text that a hook added after the person's, but not for a message that only begins alike", () => {
    expect(recordedPosition([sent("go"), reply()], 0, [asked(2, "go\n\n[note]")])).toBe(2);
    expect(recordedPosition([sent("go"), reply()], 0, [asked(2, "go on")])).toBeUndefined();
  });

  it("never gives the run of another message for one that did not reach the server", () => {
    // Sent once more after the first try failed.
    expect(find([sent("go", true), sent("go"), reply()], [asked(2, "go")])).toEqual([undefined, 2, 2]);
    // The second try is the one that failed.
    expect(find([sent("go"), reply(), ended, sent("go", true)], [asked(2, "go")])).toEqual([2, 2, 2, undefined]);
    expect(find([sent("one"), reply(), sent("lost", true), sent("two"), reply()], [asked(2, "one"), asked(4, "two")])).toEqual([2, 2, undefined, 4, 4]);
  });

  it("is none when two runs could be meant", () => {
    expect(recordedPosition([sent("go"), reply()], 0, [asked(2, "go"), asked(4, "go")])).toBeUndefined();
  });

  it("is found where only the beginning of a long message was given", () => {
    expect(recordedPosition([sent("a long message"), reply()], 0, [{ ...asked(2, "a long"), cut: true }])).toBe(2);
    expect(recordedPosition([sent("a long message"), reply()], 0, [asked(2, "a long")])).toBeUndefined();
  });

  it("reads the web's records: the text of each message, without its files", () => {
    const at = new Date(AT).toISOString();
    expect(
      recordedMessages([
        { position: 2, recorded_at: at, role: "user", blocks: [{ kind: "image", format: "image/png" }, { kind: "text", text: "see" }, { kind: "text", text: "this" }] },
        { position: 3, recorded_at: at, ended: "cancelled", turns_taken: 0 },
      ]),
    ).toEqual([asked(2, "see\n\nthis")]);
  });
});

describe("the transcript", () => {
  const show = (entries: ConversationEntry[], props: Partial<Parameters<typeof MessageList>[0]> = {}, locale = "en") =>
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
        <MessageList entries={entries} {...props} />
      </PresentationI18nProvider>,
    );
  const timed = (text: string, minute: number, more: object = {}): ConversationEntry => ({ kind: "user", text, at: AT + minute * 60_000, over: true, ...more });

  it("reports the place of the message, and offers nothing in the run that goes on", () => {
    const onFork = vi.fn();
    show([sent("one"), { kind: "tool", callId: "c", name: "grep" }, reply(), ended, sent("two"), reply()], { onFork });
    const buttons = screen.getAllByRole("button", { name: "Fork" });

    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[1]!);
    expect(onFork).toHaveBeenCalledWith(2);
  });

  it.each([
    ["en", "New from here"],
    ["zh-TW", "從這裡開始是新內容"],
  ])("says where the new part begins, above the time of its first message (%s)", (locale, words) => {
    show([timed("one", 0), reply(), timed("two", 5), reply()], { newFrom: 2 }, locale);
    const divider = screen.getByText(words).parentElement!;

    expect(divider.nextElementSibling).toHaveTextContent(/^09:17two/);
    expect(divider.previousElementSibling).toHaveTextContent(/one/);
  });

  it("draws no such line on its own", () => {
    show([timed("one", 0), reply(), timed("two", 5)]);
    expect(screen.queryByText("New from here")).toBeNull();
  });

  it("names a model that changed at a start under the usual time, and does not call that opened again", () => {
    show([timed("one", 0), reply(), timed("two", 5, { reopened: { at: AT, model: "B", before: "A", start: true } })], { newFrom: 2 });
    const run = within(screen.getByText("New from here").parentElement!.nextElementSibling as HTMLElement);

    expect(run.getByText("09:17")).toBeInTheDocument();
    expect(run.getByText(/Now with/)).toHaveTextContent(/^Now with B, before A$/);
    expect(screen.queryByText(/Opened again/)).toBeNull();
  });
});
