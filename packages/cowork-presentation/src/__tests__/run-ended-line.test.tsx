import { readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MessageList } from "../components/MessageList";
import { PresentationI18nProvider } from "../i18n/i18n";
import { initialState, reduce, runSettled, streamOpened, userPrompt, type ChatState } from "../state/chat";

const ZH = { en: {}, "zh-TW": {} };
const failed = [
  { kind: "user" as const, text: "fail now" },
  { kind: "terminated" as const, reason: "unrecoverable-error", turns: 0 },
];

describe("run-ended line", () => {
  it("sets an error ending apart, says the reply is incomplete and offers Retry", () => {
    const onRetry = vi.fn();
    render(<MessageList entries={failed} onRetry={onRetry} />);

    const line = document.querySelector(".terminated-marker");
    expect(line).toHaveClass("run-failed");
    expect(line).toHaveTextContent("Stopped because of an error");
    expect(line).toHaveTextContent("The reply was not completed.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("puts Retry inside the bordered error box, after its text", () => {
    render(<MessageList entries={failed} onRetry={() => undefined} />);

    const box = document.querySelector(".run-failed-text")!;
    const retry = screen.getByRole("button", { name: "Retry" });
    expect(box.contains(retry)).toBe(true);
    const message = box.querySelector(".run-failed-message")!;
    expect(message.compareDocumentPosition(retry) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(document.querySelector(".terminated-marker")!.children).toHaveLength(1);
  });

  it("lets Retry wrap inside the box instead of sitting outside it", () => {
    const rule = /\.run-failed-text\s*\{([^}]*)\}/.exec(readFileSync("src/styles.css", "utf8"))?.[1] ?? "";
    expect(rule).toMatch(/flex-wrap:\s*wrap/);
    expect(rule).toMatch(/border:/);
  });

  it("reads the error ending in zh-TW", () => {
    render(
      <PresentationI18nProvider messages={ZH} defaultLocale="zh-TW">
        <MessageList entries={failed} onRetry={() => undefined} />
      </PresentationI18nProvider>,
    );

    const line = document.querySelector(".terminated-marker");
    expect(line).toHaveTextContent("因錯誤而停止");
    expect(line).toHaveTextContent("這則回覆沒有完成。");
    expect(screen.getByRole("button", { name: "重試" })).toBeInTheDocument();
  });

  it("keeps a normal ending plain, with no Retry", () => {
    render(
      <MessageList
        entries={[{ kind: "terminated", reason: "natural-completion", turns: 1 }]}
        onRetry={() => undefined}
      />,
    );

    expect(document.querySelector(".terminated-marker")).not.toHaveClass("run-failed");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("names the user's own Stop and leaves out a turn count it does not know", () => {
    render(
      <MessageList entries={[{ kind: "terminated", reason: "cancelled", source: "stop", byUser: true }]} />,
    );

    expect(document.querySelector(".terminated-marker")).toHaveTextContent("Run ended — stopped by you");
    expect(document.querySelector(".terminated-marker")).not.toHaveTextContent("turn");
  });
});

describe("runSettled", () => {
  const running: ChatState = userPrompt(initialState, "go");

  it("ends a running run once and leaves a run the stream already ended alone", () => {
    const settled = runSettled(running, { reason: "cancelled", source: "stop", byUser: true });
    expect(settled.status).toBe("terminated");
    expect(settled.entries.at(-1)).toEqual({ kind: "terminated", reason: "cancelled", source: "stop", byUser: true });

    const streamed = reduce(running, { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    expect(runSettled(streamed, { reason: "natural-completion", turns: 1, source: "outcome" })).toBe(streamed);
  });

  it("does not touch a connection error the user is retrying", () => {
    const errored: ChatState = { ...running, status: "error" };
    expect(runSettled(errored, { reason: "natural-completion", turns: 1, source: "outcome" })).toBe(errored);
  });

  it("lets a late run-terminated replace the inferred line instead of adding one", () => {
    const stopped = runSettled(running, { reason: "cancelled", source: "stop", byUser: true });
    const late = reduce(stopped, { type: "run-terminated", payload: { reason: "cancelled", turns_taken: 2 } });
    expect(late.entries.filter((entry) => entry.kind === "terminated")).toEqual([
      { kind: "terminated", reason: "cancelled", turns: 2, byUser: true },
    ]);
  });

  it("puts output that arrives after the submit's outcome before the inferred line, until a new stream opens", () => {
    const settled = runSettled(running, { reason: "natural-completion", turns: 1, source: "outcome" });
    const late = reduce(settled, { type: "assistant-output-increment", payload: { text: "hi" } });
    expect(late.entries.map((entry) => entry.kind)).toEqual(["user", "assistant", "terminated"]);

    // A reopened stream carries only new runs: the earlier line is final and stays put.
    const reopened = streamOpened(userPrompt(settled, "again"));
    const next = reduce(reopened, { type: "assistant-output-increment", payload: { text: "two" } });
    expect(next.entries.map((entry) => entry.kind)).toEqual(["user", "terminated", "user", "assistant"]);
  });
});
