import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApprovalDock } from "../components/ApprovalDock";
import { PresentationI18nProvider } from "../i18n/i18n";
import { initialState, reduce, userPrompt, type RawEvent } from "../state/chat";

const ASKED = 1_000_000;
const asks = (request_id: string): RawEvent => ({
  type: "approval-requested",
  payload: { request_id, tool_name: "write_file", input_summary: "a.md" },
});

function show(askedAt?: number, locale = "en") {
  return render(
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      <ApprovalDock toolName="write_file" input={{ path: "a.md", content: "x" }} askedAt={askedAt} onDecide={vi.fn()} />
    </PresentationI18nProvider>,
  );
}

describe("how long an approval has waited (#81)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(ASKED);
  });
  afterEach(() => vi.useRealTimers());

  it("counts on while it waits, and not in the text that is read out", () => {
    show(ASKED);
    expect(screen.queryByText(/waiting/)).toBeNull();

    act(() => void vi.advanceTimersByTime(134_000));

    expect(screen.getByText("waiting 2:14")).toBeInTheDocument();
    expect(screen.getByRole("status")).not.toHaveTextContent("2:14");
  });

  it("is in the window's language", () => {
    show(ASKED - 61_000, "zh-TW");
    expect(screen.getByText("已等 1:01")).toBeInTheDocument();
  });

  it("says nothing when the host does not know the time", () => {
    show();
    act(() => void vi.advanceTimersByTime(5_000));
    expect(screen.queryByText(/waiting/)).toBeNull();
  });

  it("starts at the request, again for the next one, and not when the same one is sent again", () => {
    const first = reduce(userPrompt(initialState, "go", ASKED), asks("r1"), ASKED + 1_000);
    expect(first.pendingApproval?.askedAt).toBe(ASKED + 1_000);
    expect(reduce(first, asks("r1"), ASKED + 9_000).pendingApproval?.askedAt).toBe(ASKED + 1_000);
    expect(reduce(first, asks("r2"), ASKED + 9_000).pendingApproval?.askedAt).toBe(ASKED + 9_000);
  });
});
