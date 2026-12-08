import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { RawEvent } from "@web/api/types";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { SidecarTransport } from "../sidecar";
import { pressTab } from "./tab-order";

// 096 US5 (FR-021, FR-022, SC-007): one answer to a question, and focus that
// stays inside both decision dialogs.

const APPROVAL: RawEvent = {
  type: "approval-requested",
  payload: { request_id: "approval-1", call_id: "call-1", tool_name: "write_file", input_summary: "path='x'" },
} as RawEvent;

function questionEvent(options: string[]): RawEvent {
  return {
    type: "question-asked",
    payload: { request_id: "question-1", questions: [{ text: "Pick one", options }] },
  } as RawEvent;
}

async function openDialog(event: RawEvent, testId: string) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const cancel = vi.fn(() => release());
  const answerApproval = vi.fn();
  const answerQuestion = vi.fn();
  const transport = {
    run: async function* () {
      yield event;
      await gate;
      yield { type: "run-terminated", payload: { reason: "cancelled", turns_taken: 1 } } as RawEvent;
    },
    answerApproval,
    answerQuestion,
    cancel,
    status: async () => ({ ready: true }),
    dispose: async () => undefined,
    listSessions: async () => [],
    listProjects: async () => [],
    listWorkspaces: async () => [],
    setDraft: () => undefined,
    clearDraft: () => undefined,
    activeSessionId: null,
    activeSubscriptionId: null,
  } as unknown as SidecarTransport;
  render(
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>,
  );
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
  fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
  const dialog = await screen.findByTestId(testId);
  return { dialog, cancel, answerApproval, answerQuestion };
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("a question allows one answer (096 FR-021)", () => {
  it("draws one-choice controls and choosing a second clears the first", async () => {
    const { dialog, answerQuestion } = await openDialog(questionEvent(["A", "B", "C"]), "question");

    expect(within(dialog).queryAllByRole("checkbox")).toHaveLength(0);
    const radios = within(dialog).getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((radio) => radio.checked)).toEqual([false, false, false]);

    fireEvent.click(radios[0]!);
    fireEvent.click(radios[1]!);
    expect(radios.map((radio) => radio.checked)).toEqual([false, true, false]);

    fireEvent.click(within(dialog).getByText("Send"));
    expect(answerQuestion).toHaveBeenCalledWith("question-1", ["B"]);
  });

  it("uses a one-choice control for a question with a single option too", async () => {
    const { dialog } = await openDialog(questionEvent(["Only"]), "question");

    expect(within(dialog).getAllByRole("radio")).toHaveLength(1);
    expect(within(dialog).queryAllByRole("checkbox")).toHaveLength(0);
  });

  it.each([
    ["en", "Choose one"],
    ["zh-TW", "請選擇一個"],
  ] as const)("says to choose one, in %s", async (locale, hint) => {
    localStorage.setItem("loopplane-locale", locale);
    const { dialog } = await openDialog(questionEvent(["A", "B"]), "question");

    expect(within(dialog).getByText(hint)).toBeInTheDocument();
    expect(dialog.textContent).not.toMatch(/question\./);
  });
});

describe("focus stays inside the open dialogs (096 FR-022, SC-007)", () => {
  it.each([
    ["question", questionEvent(["A", "B", "C"]), "question"],
    ["approval", APPROVAL, "approval"],
  ] as const)("keeps Tab and Shift+Tab inside the %s dialog over twenty presses each", async (_name, event, testId) => {
    const { dialog } = await openDialog(event, testId);
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));

    for (let i = 0; i < 20; i += 1) {
      pressTab(false);
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    for (let i = 0; i < 20; i += 1) {
      pressTab(true);
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
  });

  it("reaches Stop run by Tab in both directions without leaving the question", async () => {
    const { dialog } = await openDialog(questionEvent(["A", "B"]), "question");
    const stop = within(dialog).getByTestId("dialog-stop-run");
    const seen = new Set<Element | null>();
    for (let i = 0; i < 6; i += 1) {
      pressTab(false);
      seen.add(document.activeElement);
    }
    expect(seen.has(stop)).toBe(true);
  });
});

describe("Escape and Stop run behave as before (096 FR-022)", () => {
  it("Escape in the approval dialog is a deny", async () => {
    const { dialog, answerApproval, cancel } = await openDialog(APPROVAL, "approval");
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));

    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });

    expect(answerApproval).toHaveBeenCalledWith("approval-1", false);
    expect(cancel).not.toHaveBeenCalled();
  });

  it("Escape in the question dialog closes it without an answer", async () => {
    const { dialog, answerQuestion, cancel } = await openDialog(questionEvent(["A", "B"]), "question");
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));

    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });

    await waitFor(() => expect(screen.queryByTestId("question")).toBeNull());
    expect(answerQuestion).not.toHaveBeenCalled();
    expect(cancel).not.toHaveBeenCalled();
  });

  it.each([
    ["approval", APPROVAL, "approval"],
    ["question", questionEvent(["A", "B"]), "question"],
  ] as const)("Stop run in the %s dialog ends the run without answering", async (_name, event, testId) => {
    const { dialog, cancel, answerApproval, answerQuestion } = await openDialog(event, testId);

    fireEvent.click(within(dialog).getByTestId("dialog-stop-run"));

    expect(cancel).toHaveBeenCalledTimes(1);
    expect(answerApproval).not.toHaveBeenCalled();
    expect(answerQuestion).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByTestId(testId)).toBeNull());
  });
});
