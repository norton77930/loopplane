import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn, type ActivityColumnProps } from "../components/ActivityColumn";
import { MessageList } from "../components/MessageList";
import { PresentationI18nProvider } from "../i18n/i18n";
import { initialState, reduce, runSettled, userPrompt, type ChatState, type RawEvent } from "../state/chat";

const SENT = 1_000_000;
const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });
const text = (value: string) => ev("assistant-output-increment", { text: value });
const ended = (reason: string, turns = 1) => ev("run-terminated", { reason, turns_taken: turns });

function chatOf(events: RawEvent[]): ChatState {
  return events.reduce((state, event, index) => reduce(state, event, SENT + (index + 1) * 1000), userPrompt(initialState, "go", SENT));
}

function show(chat: ChatState, props: Partial<ActivityColumnProps> = {}, locale = "en") {
  return render(
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      <ActivityColumn chat={chat} now={SENT + 49_000} {...props} />
    </PresentationI18nProvider>,
  );
}

const grep = [
  ev("tool-call-started", { call_id: "c1", tool_name: "grep", input: { pattern: "x" } }),
  ev("tool-call-completed", { call_id: "c1", outcome: "success", outputs: [{ kind: "text", text: "a:1: x" }] }),
];

/** One run per kind of ending, each as the host would receive it. */
const KINDS: Record<string, ChatState> = {
  completed: chatOf([...grep, text("done"), ended("natural-completion", 3)]),
  stopped: runSettled(chatOf([text("part")]), { reason: "cancelled", source: "stop", byUser: true, at: SENT + 9_000 }),
  failed: chatOf([ended("unrecoverable-error", 0)]),
  limited: chatOf([...grep, text("part"), ended("turn-budget-exhausted", 12)]),
};

const ending = () => screen.getByTestId("run-ending");

describe("a run's ending, written once at the end of the timeline", () => {
  it("says a completed run completed, with its turns, and offers no action", () => {
    show(KINDS.completed!);

    expect(ending()).toHaveTextContent("Completed · 3 turns");
    expect(within(ending()).queryByRole("button")).toBeNull();
  });

  it("says how long a completed run took, after its turns", () => {
    show(KINDS.completed!);

    // The run began at SENT and its ending arrived four seconds later.
    expect(ending()).toHaveTextContent("Completed · 3 turns · 4 s");
  });

  it("says how long a run took in minutes once it passes one", () => {
    const long = reduce(userPrompt(initialState, "go", SENT), ended("natural-completion", 2), SENT + 372_000);
    show(long);

    expect(ending()).toHaveTextContent("Completed · 2 turns · 6:12");
  });

  it("says how long a run you stopped took, in zh-TW too", () => {
    show(KINDS.stopped!);
    expect(ending()).toHaveTextContent("Stopped by you · 9 s");
    show(KINDS.stopped!, {}, "zh-TW");
    expect(screen.getAllByTestId("run-ending")[1]).toHaveTextContent("已由你停止 · 9 秒");
  });

  it("leaves the time out of a failure and a limit, which say their cause instead", () => {
    show(KINDS.failed!);
    expect(ending()).not.toHaveTextContent(/\d+ s\b/);
    show(KINDS.limited!);
    expect(screen.getAllByTestId("run-ending")[1]).not.toHaveTextContent(/\d+ s\b/);
  });

  it("says a run you stopped was stopped by you, and says what is kept", () => {
    show(KINDS.stopped!);

    expect(ending()).toHaveTextContent("Stopped by you");
    expect(ending()).toHaveTextContent("The partial reply is kept. Tools that were running were cancelled.");
    expect(within(ending()).queryByRole("button")).toBeNull();
  });

  it("gives a failed run its cause and Retry, which sends the last message again", () => {
    const onRetry = vi.fn();
    show(KINDS.failed!, { onRetry });

    expect(ending()).toHaveTextContent("Failed · 0 turns");
    expect(ending()).toHaveTextContent("The run stopped because of an error, so the reply is incomplete.");
    fireEvent.click(within(ending()).getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("keeps Retry in its place while nothing can be sent, but holds it", () => {
    const onRetry = vi.fn();
    show(KINDS.failed!, { onRetry, canRetry: false });

    const retry = within(ending()).getByRole("button", { name: "Retry" });
    expect(retry).toBeDisabled();
    fireEvent.click(retry);
    expect(onRetry).not.toHaveBeenCalled();
  });

  it("offers no Retry where the host cannot resend", () => {
    show(KINDS.failed!);

    expect(within(ending()).queryByRole("button")).toBeNull();
  });

  it("names the limit a run reached and offers the next step", () => {
    const onFollowUp = vi.fn();
    show(KINDS.limited!, { onFollowUp });

    expect(ending()).toHaveTextContent("Stopped at a limit · 12 turns");
    expect(ending()).toHaveTextContent("The run used all the turns it was allowed.");
    fireEvent.click(within(ending()).getByRole("button", { name: "Write a follow-up" }));
    expect(onFollowUp).toHaveBeenCalledTimes(1);
  });

  it("tells a spending limit from a turn limit", () => {
    show(chatOf([text("part"), ended("budget-exceeded", 4)]));

    expect(ending()).toHaveTextContent("The run reached its spending limit.");
  });

  it("is the last entry of the timeline, after the tool calls", () => {
    show(KINDS.completed!);

    const entries = within(screen.getByRole("list", { name: "Tool calls" })).getAllByRole("listitem");
    expect(entries[entries.length - 1]).toBe(ending());
    expect(entries).toHaveLength(2);
  });

  it("shows nothing while a run is still going or before the first run", () => {
    const { unmount } = show(chatOf([text("working")]));
    expect(screen.queryByTestId("run-ending")).toBeNull();
    unmount();
    show(initialState);
    expect(screen.queryByTestId("run-ending")).toBeNull();
  });

  it("never prints an internal value, whatever the runtime called the ending", () => {
    for (const reason of ["natural-completion", "cancelled", "unrecoverable-error", "turn-budget-exhausted", "budget-exceeded", "tool_loop_detected"]) {
      const { unmount } = show(chatOf([text("x"), ended(reason, 2)]), { onRetry: () => undefined, onFollowUp: () => undefined });
      // The stopped ending's own sentence says "cancelled" of the tools; that is its wording, not the reason.
      expect(ending().textContent!.replace("Tools that were running were cancelled.", "")).not.toMatch(/natural-completion|cancelled|unrecoverable|budget-exhausted|budget-exceeded|tool_loop|[a-z]+_[a-z]+|\bundefined\b|\bnull\b/);
      unmount();
    }
  });

  it("reads each ending in zh-TW, with no English left in it", () => {
    for (const chat of Object.values(KINDS)) {
      const { unmount } = show(chat, { onRetry: () => undefined, onFollowUp: () => undefined }, "zh-TW");
      expect(ending().textContent).not.toMatch(/[A-Za-z]{2,}/);
      expect(ending().textContent!.length).toBeGreaterThan(4);
      unmount();
    }
    show(KINDS.failed!, { onRetry: () => undefined }, "zh-TW");
    expect(ending()).toHaveTextContent("失敗 · 0 個回合");
    expect(within(ending()).getByRole("button", { name: "重試" })).toBeInTheDocument();
  });

  it("shows no elapsed time for a run that failed before it took any", () => {
    const instant = [ev("run-terminated", { reason: "unrecoverable-error", turns_taken: 0 })].reduce(
      (state, event) => reduce(state, event, SENT),
      userPrompt(initialState, "go", SENT),
    );
    show(instant);

    expect(screen.queryByText(/elapsed/)).toBeNull();
    // A run that took time still says how long.
    show(KINDS.completed!);
    expect(screen.getByText(/elapsed 0:0\d/)).toBeInTheDocument();
  });

  it("leaves the host's own ending in place of the shared one", () => {
    show(KINDS.failed!, { ending: <p>host ending</p> });

    expect(screen.getByText("host ending")).toBeInTheDocument();
    expect(screen.queryByTestId("run-ending")).toBeNull();
  });
});

describe("the conversation does not repeat the ending", () => {
  it("draws no banner for any kind of ending", () => {
    for (const reason of ["natural-completion", "cancelled", "unrecoverable-error", "turn-budget-exhausted"]) {
      const { unmount } = render(
        <MessageList entries={[{ kind: "user", text: "go" }, { kind: "terminated", reason, turns: 1 }]} />,
      );
      expect(screen.queryByText(/run ended|stopped because|retry/i)).toBeNull();
      expect(document.querySelector(".terminated-marker")).toBeNull();
      unmount();
    }
  });
});

describe("a refused key's next step (#81)", () => {
  const refused = chatOf([ev("run-terminated", { reason: "unrecoverable-error", turns_taken: 0, cause: "auth-rejected" })]);

  it("offers the provider settings first and Retry second", () => {
    const onOpenProviderSettings = vi.fn();
    const onRetry = vi.fn();
    show(refused, { onOpenProviderSettings, onRetry });

    const [first, second] = within(ending()).getAllByRole("button");
    expect(first).toHaveTextContent("Open provider settings");
    expect(first).toHaveClass("primary");
    expect(second).toHaveTextContent("Retry");
    expect(second).not.toHaveClass("primary");
    fireEvent.click(first!);
    expect(onOpenProviderSettings).toHaveBeenCalledTimes(1);
    expect(onRetry).not.toHaveBeenCalled();
    fireEvent.click(second!);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("keeps Retry alone where the host has no provider settings", () => {
    show(refused, { onRetry: vi.fn() });

    expect(within(ending()).getAllByRole("button")).toHaveLength(1);
    expect(within(ending()).getByRole("button", { name: "Retry" })).toHaveClass("primary");
  });

  it("does not send another failure to the provider settings", () => {
    show(KINDS.failed!, { onOpenProviderSettings: vi.fn(), onRetry: vi.fn() });

    expect(within(ending()).queryByRole("button", { name: "Open provider settings" })).toBeNull();
  });
});
