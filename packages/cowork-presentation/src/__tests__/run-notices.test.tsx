// The runtime's warnings in the activity column (issue #46).

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { PresentationI18nProvider } from "../i18n/i18n";
import { initialState, reduce, runSettled, userPrompt, type ChatState, type RawEvent } from "../state/chat";

const SENT = 1_000_000;
const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });
const warn = (category: string, message: string, severity = "warning") => ev("diagnostic", { severity, category, message });
const ended = (reason: string, cause?: string) =>
  ev("run-terminated", { reason, turns_taken: 0, ...(cause ? { cause } : {}) });

const PRICE = warn("budget", "model has no configured price; the USD budget cap is not enforced for this turn");
const LEDGER = warn("budget", "the usage ledger is unavailable; the per-user monthly cap is not enforced for this turn");
const COMPACTED = (counts: string) => warn("compaction", `compacted earlier messages: ${counts}`, "info");
const TIMEOUT = warn("gateway", "run_command exceeded its time limit");
const RULE = "Remove the customer number, then send it again.";
const HOOK = warn("hooks", RULE);
const BLOCKED = ended("cancelled", "prompt-blocked");

const after = (events: RawEvent[], from: ChatState) => events.reduce((state, event) => reduce(state, event, SENT), from);
const chatOf = (events: RawEvent[]) => after(events, userPrompt(initialState, "go", SENT));

function column(chat: ChatState, locale = "en") {
  return (
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      <ActivityColumn chat={chat} now={SENT} onRetry={() => undefined} />
    </PresentationI18nProvider>
  );
}
const show = (chat: ChatState, locale = "en") => render(column(chat, locale));

const panel = () => document.querySelector<HTMLElement>(".run-notices");
const items = () =>
  [...(panel()?.querySelectorAll("li") ?? [])].map((item) => [
    item.querySelector("strong")!.textContent,
    item.querySelector("p")!.textContent,
  ]);
const card = () => screen.getByTestId("run-ending");
const reasons = () => [...card().querySelectorAll(".run-ending-cause")].map((line) => line.textContent);

describe("what the reducer keeps of the runtime's warnings", () => {
  it("has no notices field until there is a warning", () => {
    expect("notices" in chatOf([ev("assistant-output-increment", { text: "hi" })])).toBe(false);
    expect(chatOf([PRICE]).notices).toHaveLength(1);
  });

  it("keeps a warning once however often it repeats", () => {
    expect(chatOf([PRICE, PRICE, LEDGER, PRICE, LEDGER]).notices?.map((notice) => notice.kind)).toEqual(["price", "ledger"]);
  });

  it.each([
    [
      "reply-ignored",
      "dispatcher",
      "approval decision ignored: unknown or already-resolved request r-1",
      "question answer ignored: unknown or already-resolved request r-2",
    ],
    ["record-lost", "checkpoint", "skipped a corrupt checkpoint record at line 3", "skipped a corrupt checkpoint record at line 9"],
    [
      "record-lost",
      "checkpoint",
      "skipped a corrupt checkpoint record in session s-1",
      "skipped a corrupt checkpoint record in session s-2",
    ],
    [
      "call-repaired",
      "checkpoint",
      "repaired dangling tool call c1 with a synthetic error result",
      "repaired dangling tool call c2 with a synthetic error result",
    ],
  ])("counts two %s warnings that differ only in an id or a line as one", (kind, category, first, second) => {
    expect(chatOf([warn(category, first), warn(category, second)]).notices?.map((notice) => notice.kind)).toEqual([kind]);
  });

  it("keeps one notice for a run that shortened its earlier messages more than once", () => {
    const chat = chatOf([COMPACTED("21 messages became 5"), COMPACTED("23 messages became 5")]);

    expect(chat.notices?.map((notice) => notice.kind)).toEqual(["compacted"]);
  });

  it("keeps a warning it does not recognise once per message", () => {
    const chat = chatOf([warn("other", "first thing"), warn("other", "first thing"), warn("other", "second thing", "error")]);

    expect(chat.notices).toEqual([
      { kind: "unknown", message: "first thing" },
      { kind: "unknown", message: "second thing" },
    ]);
  });

  it.each([
    ["an info diagnostic", warn("budget", "model has no configured price", "info")],
    ["another info diagnostic about compaction", warn("compaction", "nothing to compact", "info")],
    ["an info diagnostic it does not know", warn("other", "compacted earlier messages", "info")],
    ["a tool warning, which the tool's card already says", TIMEOUT],
    ["a rule with no reason", warn("hooks", "  ")],
  ])("leaves the state as it was for %s", (_name, event) => {
    const before = chatOf([]);

    expect(reduce(before, event, SENT)).toBe(before);
  });

  it("clears them when the next message is sent", () => {
    const next = userPrompt(chatOf([PRICE, ended("natural-completion")]), "again", SENT);

    expect("notices" in next).toBe(false);
  });

  it("keeps the same notices when a run's events are replayed, and clears them on the next message", () => {
    const replayed = after([PRICE, PRICE, LEDGER, ended("natural-completion")], initialState);

    expect(replayed.notices?.map((notice) => notice.kind)).toEqual(["price", "ledger"]);
    expect("notices" in userPrompt(replayed, "again", SENT)).toBe(false);
  });
});

const SESSION_ID = "0f8e2c71";
const KNOWN: Array<[name: string, event: RawEvent, en: [string, string], zh: [string, string]]> = [
  [
    "a model with no price",
    PRICE,
    ["Spending limit not applied", "This model has no price set, so its cost cannot be counted. This does not stop the run."],
    ["費用上限沒有生效", "這個模型沒有設定價格,無法計算費用。這不會中斷執行。"],
  ],
  [
    "an unreadable ledger",
    LEDGER,
    ["Monthly limit not applied", "Earlier usage could not be read. This does not stop the run."],
    ["每月上限沒有生效", "讀不到之前的用量紀錄。這不會中斷執行。"],
  ],
  [
    "a rejected message",
    warn("dispatcher", "input rejected: a turn is already active"),
    ["Message not sent", "Another run was still going. Wait for it to end, then send it again."],
    ["訊息沒有送出", "另一次執行還在進行。請等它結束後再傳送。"],
  ],
  [
    "an ignored approval",
    warn("dispatcher", `approval decision ignored: unknown or already-resolved request ${SESSION_ID}`),
    ["Your answer was not used", "The request had already been settled or was no longer open."],
    ["你的回應沒有生效", "這個請求已經處理過,或已經失效。"],
  ],
  [
    "an ignored answer",
    warn("dispatcher", `question answer ignored: unknown or already-resolved request ${SESSION_ID}`),
    ["Your answer was not used", "The request had already been settled or was no longer open."],
    ["你的回應沒有生效", "這個請求已經處理過,或已經失效。"],
  ],
  [
    "a corrupt record",
    warn("checkpoint", `skipped a corrupt checkpoint record in session ${SESSION_ID}`),
    ["Part of the earlier conversation is missing", "A saved record could not be read and was skipped."],
    ["先前的對話有部分遺失", "有一筆儲存的紀錄讀不到,已略過。"],
  ],
  [
    "a repaired call",
    warn("checkpoint", `repaired dangling tool call ${SESSION_ID} with a synthetic error result`),
    ["A tool was interrupted last time", "It never reported a result, so it is recorded as interrupted."],
    ["上次有工具被中斷", "它沒有回報結果,已記錄為中斷。"],
  ],
  [
    "a hook that failed",
    warn("hooks", "a hook for before-tool failed and was skipped"),
    ["A rule was skipped", "A rule set up for this app failed, so it was not applied."],
    ["有規則被略過", "應用程式設定的規則執行失敗,所以沒有套用。"],
  ],
  [
    "earlier messages that were shortened",
    COMPACTED("21 messages became 5"),
    [
      "Earlier messages were shortened",
      "The conversation was getting long, so its oldest part is now kept as a summary. This does not stop the run.",
    ],
    ["較早的訊息已精簡", "對話變得很長,最早的部分已改為保留摘要。這不會中斷執行。"],
  ],
  [
    "a warning it does not know",
    warn("other", "<b>disk</b> is nearly full"),
    ["The app reported a problem", "<b>disk</b> is nearly full"],
    ["應用程式回報了一個狀況", "<b>disk</b> is nearly full"],
  ],
];

describe("the notices panel", () => {
  describe.each(KNOWN)("for %s", (_name, event, en, zh) => {
    it.each([
      ["en", "Notices", en],
      ["zh-TW", "注意事項", zh],
    ])("says it in %s without ids", (locale, heading, words) => {
      show(chatOf([event]), locale);

      expect(items()).toEqual([words]);
      expect(panel()!.querySelector("h3")).toHaveTextContent(`${heading} 1`);
      expect(screen.getByRole("region", { name: heading })).toBe(panel());
      expect(document.body.textContent).not.toContain(SESSION_ID);
      expect(document.body.textContent).not.toContain("notices.");
    });
  });

  it("shows each warning once, with how many there are", () => {
    show(chatOf([PRICE, PRICE, LEDGER, PRICE]));

    expect(items()).toHaveLength(2);
    expect(panel()!.querySelector("h3")).toHaveTextContent("Notices 2");
  });

  it("sits between the head and the scrolling body, announced politely", () => {
    show(chatOf([PRICE]));
    const wrapper = panel()!.parentElement!;

    expect(wrapper).toHaveAttribute("aria-live", "polite");
    expect(wrapper.previousElementSibling).toHaveClass("activity-head");
    expect(wrapper.nextElementSibling).toHaveClass("activity-body");
  });

  it("draws nothing without a warning, keeping its live wrapper for the first one", () => {
    const { rerender } = show(chatOf([]));
    const wrapper = document.querySelector(".activity-head")!.nextElementSibling!;

    expect(wrapper).toHaveAttribute("aria-live", "polite");
    expect(wrapper).toBeEmptyDOMElement();

    rerender(column(chatOf([PRICE])));
    expect(wrapper).toContainElement(panel());
  });

  it("does not repeat a tool's warning", () => {
    show(chatOf([TIMEOUT]));

    expect(panel()).toBeNull();
    expect(document.body.textContent).not.toContain("exceeded its time limit");
  });

  it("can be reached by keyboard only when it has to scroll", () => {
    const { rerender } = show(chatOf([PRICE]));
    expect(panel()).not.toHaveAttribute("tabindex");

    Object.defineProperty(panel()!, "scrollHeight", { value: 400, configurable: true });
    Object.defineProperty(panel()!, "clientHeight", { value: 200, configurable: true });
    rerender(column(chatOf([PRICE, LEDGER])));

    expect(panel()).toHaveAttribute("tabindex", "0");
  });
});

describe("a message a rule blocked", () => {
  it("is not put in the panel while the run has not ended", () => {
    show(chatOf([HOOK]));

    expect(panel()).toBeNull();
    expect(document.body.textContent).not.toContain(RULE);
  });

  it.each([
    ["en", "A rule set up for this app blocked the message, so the model did not see it.", `Reason: ${RULE}`],
    ["zh-TW", "這則訊息被應用程式設定的規則擋下,模型沒有收到。", `原因:${RULE}`],
  ])("gives the cause and then the rule's reason on the ending card, in %s", (locale, cause, reason) => {
    show(chatOf([HOOK, BLOCKED]), locale);

    expect(reasons()).toEqual([cause, reason]);
    expect(panel()).toBeNull();
  });

  it("shows the rule's reason as written", () => {
    show(chatOf([warn("hooks", "no $& or <i>tags</i>"), BLOCKED]));

    expect(reasons()[1]).toBe("Reason: no $& or <i>tags</i>");
  });

  it("keeps the other warnings in the panel", () => {
    show(chatOf([PRICE, HOOK, BLOCKED]));

    expect(items().map(([title]) => title)).toEqual(["Spending limit not applied"]);
    expect(panel()!.querySelector("h3")).toHaveTextContent("Notices 1");
  });

  it("adds nothing when the rule gave no reason", () => {
    show(chatOf([warn("hooks", ""), BLOCKED]));

    expect(reasons()).toHaveLength(1);
    expect(panel()).toBeNull();
  });

  it("does not flash in the panel when the submit's answer arrives before the stream's ending", () => {
    const inferred = runSettled(chatOf([]), { reason: "cancelled", turns: 0, source: "outcome", at: SENT });
    const warned = after([HOOK], inferred);
    const { rerender } = show(warned);
    expect(panel()).toBeNull();

    rerender(column(after([BLOCKED], warned)));
    expect(panel()).toBeNull();
    expect(reasons()[1]).toBe(`Reason: ${RULE}`);
  });

  it.each([
    ["en", "A rule blocked the message"],
    ["zh-TW", "有規則擋下了訊息"],
  ])("is in the panel when the run ended some other way, in %s", (locale, title) => {
    show(chatOf([HOOK, ended("natural-completion")]), locale);

    expect(items()).toEqual([[title, RULE]]);
    expect(within(card()).queryByText(RULE, { exact: false })).toBeNull();
  });

  it("is in the panel when the person's own Stop ended the run", () => {
    const stopped = runSettled(chatOf([HOOK]), { reason: "cancelled", source: "stop", byUser: true, at: SENT });
    show(after([BLOCKED], stopped));

    expect(items()).toEqual([["A rule blocked the message", RULE]]);
    expect(reasons()).toEqual(["The partial reply is kept. Tools that were running were cancelled."]);
  });
});
