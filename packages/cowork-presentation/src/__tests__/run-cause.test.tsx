// Why a run ended, on the ending card (ADR 0026 D7).

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { PresentationI18nProvider } from "../i18n/i18n";
import { chatRunState, endedStateOf } from "../runState";
import { initialState, reduce, RUN_END_CAUSES, runSettled, userPrompt, type ChatState, type RawEvent } from "../state/chat";

const SENT = 1_000_000;
const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });
const text = (value: string) => ev("assistant-output-increment", { text: value });
const ended = (reason: string, cause?: unknown) =>
  ev("run-terminated", { reason, turns_taken: 1, ...(cause === undefined ? {} : { cause }) });

function chatOf(events: RawEvent[]): ChatState {
  return events.reduce((state, event) => reduce(state, event, SENT), userPrompt(initialState, "go", SENT));
}

function show(chat: ChatState, locale = "en") {
  return render(
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      <ActivityColumn chat={chat} now={SENT} onRetry={() => undefined} onFollowUp={() => undefined} />
    </PresentationI18nProvider>,
  );
}

const card = () => screen.getByTestId("run-ending");
const line = () => card().querySelector(".run-ending-cause")?.textContent ?? null;

const SENTENCES: Array<[cause: string, reason: string, en: string, zh: string]> = [
  [
    "auth-rejected",
    "unrecoverable-error",
    "The model provider rejected the API key. Check the key and its permissions, then retry.",
    "模型供應商拒絕了 API 金鑰。請檢查金鑰和權限,然後重試。",
  ],
  [
    "model-not-found",
    "unrecoverable-error",
    "The model provider does not know this model. Choose another model or check its name, then retry.",
    "模型供應商找不到這個模型。請換一個模型或檢查名稱,然後重試。",
  ],
  [
    "rate-limited",
    "unrecoverable-error",
    "The model provider is receiving too many requests. Wait a moment, then retry.",
    "模型供應商收到太多請求。請稍等一下再重試。",
  ],
  [
    "provider-unavailable",
    "unrecoverable-error",
    "The model provider is busy or has a problem. Wait a moment, then retry.",
    "模型供應商忙碌或發生問題。請稍等一下再重試。",
  ],
  [
    "connection-failed",
    "unrecoverable-error",
    "The model provider could not be reached. Check your network connection, then retry.",
    "連不上模型供應商。請檢查網路連線,然後重試。",
  ],
  [
    "billing",
    "unrecoverable-error",
    "The model provider account has no credit or quota left. Check its billing, then retry.",
    "模型供應商帳戶的額度已用完。請檢查帳務設定,然後重試。",
  ],
  [
    "context-too-long",
    "unrecoverable-error",
    "The conversation is too long for this model. Start a new conversation.",
    "對話太長,超出這個模型的上限。請開一個新對話。",
  ],
  [
    "output-limit",
    "natural-completion",
    "The reply was cut off at the output limit. Send a follow-up to carry on.",
    "回覆達到輸出上限而被截斷。可以傳送後續訊息請它繼續。",
  ],
  [
    "declined",
    "natural-completion",
    "The model declined to answer. Try rephrasing your request.",
    "模型拒絕回答。可以換個說法再試一次。",
  ],
  [
    "prompt-blocked",
    "cancelled",
    "A rule set up for this app blocked the message, so the model did not see it.",
    "這則訊息被應用程式設定的規則擋下,模型沒有收到。",
  ],
];

describe.each(SENTENCES)("the ending card for %s", (cause, reason, en, zh) => {
  it.each([
    ["en", en],
    ["zh-TW", zh],
  ])("says why in %s", (locale, sentence) => {
    show(chatOf([text("part"), ended(reason, cause)]), locale);

    expect(line()).toBe(sentence);
    expect(card()).not.toHaveTextContent("runEnding.");
  });
});

describe("every cause the client keeps", () => {
  it.each(RUN_END_CAUSES.flatMap((cause) => ["en", "zh-TW"].map((locale) => [cause, locale] as const)))(
    "has a sentence for %s in %s",
    (cause, locale) => {
      show(chatOf([ended("unrecoverable-error", cause)]), locale);

      const sentence = line();
      expect(sentence).not.toBeNull();
      // A missing entry would show its own key, or the other language's words.
      expect(sentence).not.toContain("runEnding.");
      expect(SENTENCES.map(([, , en, zh]) => (locale === "en" ? en : zh))).toContain(sentence);
    },
  );
});

// The desktop window gives this ending itself (#96); the runtime that stopped cannot send it.
describe("the local runtime stopped under the run", () => {
  const lost = () =>
    runSettled(chatOf([text("part")]), {
      reason: "unrecoverable-error",
      cause: "runtime-lost",
      source: "outcome",
      at: SENT,
    });

  it.each([
    ["en", "The local runtime stopped, so the reply is incomplete. Once it is running again, retry."],
    ["zh-TW", "本機執行環境已停止,回覆沒有完成。等它恢復執行後再重試。"],
  ])("fails the run and says so in %s", (locale, sentence) => {
    const chat = lost();
    show(chat, locale);

    expect(chatRunState(chat)).toBe("failed");
    expect(line()).toBe(sentence);
    expect(within(card()).getByRole("button")).toBeEnabled();
  });

  it("is not a cause an event can carry", () => {
    const chat = chatOf([ended("unrecoverable-error", "runtime-lost")]);

    expect(RUN_END_CAUSES).not.toContain("runtime-lost");
    expect(chat.entries.at(-1)).toEqual({ kind: "terminated", reason: "unrecoverable-error", turns: 1 });
    show(chat);
    expect(line()).toMatch(/^The run stopped because of an error/);
  });
});

describe("a cause this client does not know", () => {
  it.each([["quantum-flux"], [""], [7], [null], [{ code: "quantum-flux" }]])(
    "drops %j and keeps the general text",
    (cause) => {
      const chat = chatOf([ended("unrecoverable-error", cause)]);
      expect(chat.entries.at(-1)).toEqual({ kind: "terminated", reason: "unrecoverable-error", turns: 1 });

      show(chat);
      expect(line()).toMatch(/^The run stopped because of an error/);
      expect(document.body.textContent).not.toContain("quantum-flux");
    },
  );

  it("leaves a completed run with no line", () => {
    show(chatOf([text("done"), ended("natural-completion", "quantum-flux")]));

    expect(card()).toHaveAttribute("data-state", "completed");
    expect(line()).toBeNull();
  });
});

describe("a reply cut at the output limit", () => {
  const cut = () => chatOf([text("part"), ended("natural-completion", "output-limit")]);

  it("is limited, not completed", () => {
    expect(endedStateOf("natural-completion", false, "output-limit")).toBe("limited");
    expect(chatRunState(cut())).toBe("limited");
  });

  it("takes the limited look on the card and the column head, with a follow-up button", () => {
    show(cut());

    expect(card()).toHaveAttribute("data-state", "limited");
    expect(card()).toHaveTextContent("Stopped at a limit");
    expect(card()).not.toHaveTextContent("Completed");
    expect(within(card()).getByRole("button", { name: "Write a follow-up" })).toBeInTheDocument();
    expect(document.querySelector(".run-state")).toHaveAttribute("data-state", "limited");
  });

  it("keeps its cause when the stream's ending replaces the inferred one", () => {
    const inferred = runSettled(chatOf([text("part")]), { reason: "natural-completion", source: "outcome", at: SENT });
    const replaced = reduce(inferred, ended("natural-completion", "output-limit"), SENT);

    expect(replaced.entries.filter((entry) => entry.kind === "terminated")).toEqual([
      { kind: "terminated", reason: "natural-completion", turns: 1, cause: "output-limit" },
    ]);
    expect(chatRunState(replaced)).toBe("limited");
  });
});

describe("a reply cut because the context window filled up", () => {
  const cut = () => chatOf([text("part"), ended("natural-completion", "context-too-long")]);

  it("is limited, not completed", () => {
    expect(endedStateOf("natural-completion", false, "context-too-long")).toBe("limited");
    expect(chatRunState(cut())).toBe("limited");
    show(cut());
    expect(card()).toHaveAttribute("data-state", "limited");
    expect(card()).not.toHaveTextContent("Completed");
    expect(line()).toBe("The conversation is too long for this model. Start a new conversation.");
  });
});

describe("the other endings a cause can come with", () => {
  it("leaves a declined reply completed, with no button", () => {
    show(chatOf([ended("natural-completion", "declined")]));

    expect(card()).toHaveAttribute("data-state", "completed");
    expect(within(card()).queryByRole("button")).toBeNull();
  });

  it("does not say the person stopped a message that a rule blocked", () => {
    const chat = chatOf([ended("cancelled", "prompt-blocked")]);
    show(chat);

    expect(chatRunState(chat)).toBe("failed");
    expect(card().textContent).not.toContain("Stopped by you");
    expect(endedStateOf("cancelled", true, "prompt-blocked")).toBe("stopped");
  });

  it("keeps the person's own Stop text whatever the cause", () => {
    const chat = chatOf([ended("cancelled", "prompt-blocked")]);
    const byUser: ChatState = {
      ...chat,
      entries: chat.entries.map((entry) => (entry.kind === "terminated" ? { ...entry, byUser: true as const } : entry)),
    };
    show(byUser);

    expect(line()).toBe("The partial reply is kept. Tools that were running were cancelled.");
  });
});
