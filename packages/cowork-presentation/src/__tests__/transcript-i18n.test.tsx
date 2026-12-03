import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MessageList } from "../components/MessageList";
import { PresentationI18nProvider } from "../i18n/i18n";
import { VOCABULARY_EN, terminationReasonLabel } from "../vocabulary";

const KNOWN_REASONS = [
  "natural-completion",
  "turn-budget-exhausted",
  "cancelled",
  "unrecoverable-error",
  "budget-exceeded",
];

const ZH = {
  en: {},
  "zh-TW": {
    "action.fork": "分支",
    "terminated.label": "執行已結束",
    "terminated.turn.one": "{n} 個回合",
    "terminated.turn.other": "{n} 個回合",
    "terminated.reason.natural-completion": "正常完成",
  },
};

describe("terminationReasonLabel", () => {
  it("maps every known reason code to a vocabulary key with English", () => {
    for (const reason of KNOWN_REASONS) {
      const key = terminationReasonLabel(reason);
      expect(key).not.toBe(reason);
      expect(VOCABULARY_EN[key], `no English for ${reason}`).toBeTruthy();
    }
  });

  it("returns an unknown code unchanged so the raw code is what appears", () => {
    expect(terminationReasonLabel("some-future-reason")).toBe("some-future-reason");
  });
});

describe("transcript wording", () => {
  const entries = [
    { kind: "user" as const, text: "hi" },
    { kind: "terminated" as const, reason: "natural-completion", turns: 1 },
  ];

  it("reads in English by default, with a friendly reason and a turn count", () => {
    render(<MessageList entries={entries} onFork={() => undefined} />);

    expect(document.querySelector(".terminated-marker")).toHaveTextContent(
      "Run ended — completed (1 turn)",
    );
    expect(screen.getByRole("button", { name: "Fork" })).toBeInTheDocument();
  });

  it("pluralises turns and falls back to the raw code for an unknown reason", () => {
    render(
      <MessageList
        entries={[{ kind: "terminated", reason: "some-future-reason", turns: 3 }]}
      />,
    );

    expect(document.querySelector(".terminated-marker")).toHaveTextContent(
      "Run ended — some-future-reason (3 turns)",
    );
  });

  it("translates Fork and the run-end line for a host locale", () => {
    render(
      <PresentationI18nProvider messages={ZH} defaultLocale="zh-TW">
        <MessageList entries={entries} onFork={() => undefined} />
      </PresentationI18nProvider>,
    );

    expect(document.querySelector(".terminated-marker")).toHaveTextContent(
      "執行已結束 — 正常完成 (1 個回合)",
    );
    expect(screen.getByRole("button", { name: "分支" })).toBeInTheDocument();
    expect(screen.queryByText("Fork")).toBeNull();
  });

  it("still reads English for a host whose own messages omit these keys", () => {
    render(
      <PresentationI18nProvider messages={{ en: { "some.other": "x" } }}>
        <MessageList entries={entries} onFork={() => undefined} />
      </PresentationI18nProvider>,
    );

    expect(document.querySelector(".terminated-marker")).toHaveTextContent(
      "Run ended — completed (1 turn)",
    );
    expect(screen.getByRole("button", { name: "Fork" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/terminated\.|action\.fork/);
  });
});
