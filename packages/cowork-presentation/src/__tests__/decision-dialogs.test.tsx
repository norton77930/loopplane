import { readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ApprovalDialog } from "../components/ApprovalDialog";
import { QuestionDialog } from "../components/QuestionDialog";
import { PresentationI18nProvider } from "../i18n/i18n";
import { MAX_VALUE_CHARS } from "../toolInput";
import { VOCABULARY_EN, VOCABULARY_ZH_TW } from "../vocabulary";
import { pressTab } from "./tab-order";

const styles = readFileSync("src/styles.css", "utf8");

function rows() {
  return Array.from(document.querySelectorAll(".cowork-approval-input-row")).map((row) => [
    row.querySelector("dt")?.textContent,
    row.querySelector("dd")?.textContent,
  ]);
}

describe("vocabulary", () => {
  it("has Traditional Chinese for every English key", () => {
    const missing = Object.keys(VOCABULARY_EN).filter((key) => !VOCABULARY_ZH_TW[key]);
    expect(missing).toEqual([]);
  });

  it("keeps the placeholders of every English sentence", () => {
    for (const [key, english] of Object.entries(VOCABULARY_EN)) {
      const placeholders = english.match(/\{\w+\}/g) ?? [];
      for (const placeholder of placeholders) {
        expect(VOCABULARY_ZH_TW[key], key).toContain(placeholder);
      }
    }
  });
});

describe("ApprovalDialog tool input", () => {
  it("lists an object input one row per key, between the question and the buttons", () => {
    render(
      <ApprovalDialog
        toolName="publish_note"
        input={{ title: "Weekly summary", audience: "whole team", overwrite: true, tags: ["a", "b"] }}
        onDecide={vi.fn()}
      />,
    );

    expect(rows()).toEqual([
      ["title", "Weekly summary"],
      ["audience", "whole team"],
      ["overwrite", "true"],
      ["tags", JSON.stringify(["a", "b"], null, 2)],
    ]);
    const question = document.querySelector(".cowork-approval-question")!;
    const input = document.querySelector(".cowork-approval-input")!;
    const actions = document.querySelector(".cowork-dialog-actions")!;
    expect(question.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(input.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("reads the runtime's key=value summary into rows", () => {
    render(
      <ApprovalDialog
        toolName="publish_note"
        input={"title='Weekly summary', audience=\"whole, team\", count=3, items=['a', 'b'], note='it\\'s fine'"}
        onDecide={vi.fn()}
      />,
    );

    expect(rows()).toEqual([
      ["title", "Weekly summary"],
      ["audience", "whole, team"],
      ["count", "3"],
      ["items", "['a', 'b']"],
      ["note", "it's fine"],
    ]);
  });

  it("reads a JSON object string into rows", () => {
    render(<ApprovalDialog toolName="t" input={'{"path": "a.md", "n": 2}'} onDecide={vi.fn()} />);

    expect(rows()).toEqual([
      ["path", "a.md"],
      ["n", "2"],
    ]);
  });

  it("shows anything else as one block of text", () => {
    render(<ApprovalDialog toolName="t" input="just some words, not pairs" onDecide={vi.fn()} />);

    expect(rows()).toEqual([]);
    expect(document.querySelector(".cowork-approval-input")).toHaveTextContent("just some words, not pairs");
  });

  it("lists every key of a long input, each value in full, with nothing said to be cut", () => {
    const body = "This reply arrives a few words at a time. ".repeat(40);
    render(
      <ApprovalDialog
        toolName="publish_note"
        input={{ title: "Weekly summary", audience: "whole team", body, tags: ["a", "b"], overwrite: true }}
        onDecide={vi.fn()}
      />,
    );

    expect(rows().map((row) => row[0])).toEqual(["title", "audience", "body", "tags", "overwrite"]);
    expect(rows()[2]![1]).toBe(body);
    expect(document.querySelector(".cowork-approval-input-omitted")).toBeNull();
  });

  it("says in words how much of a very large value is not shown", () => {
    render(<ApprovalDialog toolName="t" input={{ blob: "q".repeat(MAX_VALUE_CHARS + 7) }} onDecide={vi.fn()} />);

    expect(document.querySelector(".cowork-approval-input-omitted")).toHaveTextContent(
      "… 7 more characters not shown",
    );
  });

  it("says it in Traditional Chinese too", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDialog toolName="t" input={{ blob: "q".repeat(MAX_VALUE_CHARS + 7) }} onDecide={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(document.querySelector(".cowork-approval-input-omitted")).toHaveTextContent("… 另有 7 個字元未顯示");
  });

  it("makes the scrolling input block reachable by keyboard and named", () => {
    render(<ApprovalDialog toolName="t" input={{ a: 1 }} onDecide={vi.fn()} />);

    const block = screen.getByRole("group", { name: "What it will be given" });
    expect(block).toHaveAttribute("tabindex", "0");
    expect(block).toHaveClass("cowork-approval-input");
  });

  it("shows no input block when there is no input", () => {
    render(<ApprovalDialog toolName="t" onDecide={vi.fn()} />);
    render(<ApprovalDialog toolName="t" input="" onDecide={vi.fn()} />);

    expect(document.querySelector(".cowork-approval-input")).toBeNull();
  });

  it("keeps the buttons in view: only the input block scrolls", () => {
    const block = /\.cowork-approval-input\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    expect(block).toMatch(/max-height:\s*min\(40d?vh,\s*16rem\)/);
    expect(block).toMatch(/overflow-y:\s*auto/);
    expect(block).not.toMatch(/overflow-y:\s*(visible|hidden)/);
    // The dialog itself must not scroll or the buttons would move with the content.
    const dialog = /\.cowork-approval-dialog\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    expect(dialog).toMatch(/max-height:/);
  });
});

describe("ApprovalDialog initial focus", () => {
  it("focuses Allow by default", () => {
    render(<ApprovalDialog toolName="t" onDecide={vi.fn()} />);

    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Allow" }));
  });

  it("focuses Deny when asked, without reordering the buttons", () => {
    const onDecide = vi.fn();
    render(<ApprovalDialog toolName="t" onDecide={onDecide} initialFocus="deny" />);

    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Deny" }));
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Allow",
      "Deny",
      "Always allow this session",
    ]);
    expect(onDecide).not.toHaveBeenCalled();
  });
});

describe("ApprovalDialog in Traditional Chinese", () => {
  it("reads in Chinese even when the host's map has none of the keys", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDialog toolName="run_command" onDecide={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByRole("dialog", { name: "核可要求" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "允許一次" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "拒絕" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "本次對話一律允許" })).toBeInTheDocument();
    expect(document.querySelector(".cowork-approval-question")).toHaveTextContent("要讓 LoopPlane 使用 run_command嗎？");
    expect(document.body.textContent).not.toMatch(/Allow|Deny|Let LoopPlane|This runs/);
  });
});

describe("QuestionDialog", () => {
  const send = () => screen.getByRole("button", { name: "Send" });

  it("says that more than one option may be chosen, and holds Send until one is", () => {
    const onAnswer = vi.fn();
    render(<QuestionDialog prompt="Pick" options={["A", "B"]} onAnswer={onAnswer} />);

    expect(screen.getByText("Choose one or more")).toBeInTheDocument();
    expect(send()).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "A" }));
    expect(send()).toBeEnabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "A" }));
    expect(send()).toBeDisabled();
  });

  it("uses radio buttons when only one option may be chosen", () => {
    const onAnswer = vi.fn();
    render(<QuestionDialog prompt="Pick" options={["A", "B"]} multiple={false} onAnswer={onAnswer} />);

    expect(screen.getByText("Choose one")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(send()).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: "A" }));
    fireEvent.click(screen.getByRole("radio", { name: "B" }));
    fireEvent.click(send());
    expect(onAnswer).toHaveBeenCalledWith(["B"]);
  });

  it("labels the free-text field and holds Send until something is typed", () => {
    const onAnswer = vi.fn();
    render(<QuestionDialog prompt="Name it" options={[]} onAnswer={onAnswer} />);

    const field = screen.getByLabelText("Your answer");
    expect(field).toHaveAttribute("placeholder", "Type your answer");
    expect(screen.getByText("Your answer").tagName).toBe("LABEL");
    expect(send()).toBeDisabled();
    fireEvent.change(field, { target: { value: "   " } });
    expect(send()).toBeDisabled();
    fireEvent.change(field, { target: { value: "Weekly" } });
    expect(send()).toBeEnabled();
    fireEvent.click(send());
    expect(onAnswer).toHaveBeenCalledWith(["Weekly"]);
  });

  it("reads in Chinese", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <QuestionDialog prompt="選哪個" options={["A"]} onAnswer={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByRole("dialog", { name: "問題" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "送出" })).toBeDisabled();
    expect(screen.getByText("可複選，請選擇一個或多個")).toBeInTheDocument();
  });
});

describe("trapFocus in the decision dialogs (096)", () => {
  function Around({ children }: { children: ReactNode }) {
    return (
      <>
        <button type="button">Outside before</button>
        {children}
        <button type="button">Outside after</button>
      </>
    );
  }
  const dialog = () => screen.getByRole("dialog");
  const inside = () => dialog().contains(document.activeElement);

  function cycle() {
    for (let press = 0; press < 20; press += 1) {
      pressTab();
      expect(inside(), `Tab ${press + 1}`).toBe(true);
    }
    for (let press = 0; press < 20; press += 1) {
      pressTab(true);
      expect(inside(), `Shift+Tab ${press + 1}`).toBe(true);
    }
  }

  describe("ApprovalDialog", () => {
    const approval = (props: Record<string, unknown> = {}) => (
      <Around>
        <ApprovalDialog toolName="write_file" input={{ path: "a.md" }} onDecide={vi.fn()} onStopRun={vi.fn()} {...props} />
      </Around>
    );

    it("keeps focus inside over twenty Tab and twenty Shift+Tab presses", () => {
      render(approval({ trapFocus: true }));

      cycle();
    });

    it("still starts on the control named by initialFocus", () => {
      const { unmount } = render(approval({ trapFocus: true, initialFocus: "deny" }));
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Deny" }));
      unmount();

      render(approval({ trapFocus: true }));
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Allow" }));
    });

    it("still reads Escape as a denial, once", () => {
      const onDecide = vi.fn();
      render(approval({ trapFocus: true, onDecide }));

      fireEvent.keyDown(document.activeElement!, { key: "Escape" });

      expect(onDecide).toHaveBeenCalledTimes(1);
      expect(onDecide).toHaveBeenCalledWith({ allow: false });
    });

    it("changes nothing without the prop: Tab past the last control leaves the dialog", () => {
      const onDecide = vi.fn();
      render(approval({ onDecide }));

      screen.getByTestId("dialog-stop-run").focus();
      pressTab();
      expect(inside()).toBe(false);
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Outside after" }));

      screen.getByRole("button", { name: "Deny" }).focus();
      fireEvent.keyDown(document.activeElement!, { key: "Escape" });
      expect(onDecide).toHaveBeenCalledTimes(1);
    });
  });

  describe("QuestionDialog", () => {
    const question = (props: Record<string, unknown> = {}) => (
      <Around>
        <QuestionDialog prompt="Pick" options={["A", "B", "C"]} onAnswer={vi.fn()} onStopRun={vi.fn()} {...props} />
      </Around>
    );

    it("keeps focus inside over twenty Tab and twenty Shift+Tab presses, with checkboxes", () => {
      render(question({ trapFocus: true }));

      cycle();
    });

    it("keeps focus inside with radio buttons, where the group is one tab stop", () => {
      render(question({ trapFocus: true, multiple: false }));

      cycle();
      fireEvent.click(screen.getByRole("radio", { name: "B" }));
      cycle();
    });

    it("keeps focus inside with a free-text answer and a sendable button", () => {
      render(question({ trapFocus: true, options: [] }));

      fireEvent.change(screen.getByLabelText("Your answer"), { target: { value: "x" } });
      cycle();
    });

    it("still closes on Escape, once", () => {
      const onClose = vi.fn();
      render(question({ trapFocus: true, onClose }));

      fireEvent.keyDown(document.activeElement!, { key: "Escape" });

      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it("changes nothing without the prop: Tab past the last control leaves the dialog", () => {
      const onClose = vi.fn();
      render(question({ onClose }));

      screen.getByTestId("dialog-stop-run").focus();
      pressTab();
      expect(inside()).toBe(false);

      screen.getByRole("checkbox", { name: "A" }).focus();
      fireEvent.keyDown(document.activeElement!, { key: "Escape" });
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });
});

describe("Stop run in the decision dialogs (095 US5)", () => {
  it("is offered only to a host that passes onStopRun", () => {
    const { unmount } = render(<ApprovalDialog toolName="t" onDecide={vi.fn()} />);
    expect(screen.queryByTestId("dialog-stop-run")).toBeNull();
    unmount();
    render(<QuestionDialog prompt="p" options={["A"]} onAnswer={vi.fn()} />);
    expect(screen.queryByTestId("dialog-stop-run")).toBeNull();
  });

  it("ends the run from an approval without deciding it", () => {
    const onDecide = vi.fn();
    const onStopRun = vi.fn();
    render(<ApprovalDialog toolName="t" onDecide={onDecide} onStopRun={onStopRun} />);

    const stop = screen.getByTestId("dialog-stop-run");
    expect(stop).toHaveAccessibleName("Stop run");
    expect(stop).toHaveAttribute("type", "button");
    fireEvent.click(stop);

    expect(onStopRun).toHaveBeenCalledTimes(1);
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("ends the run from a question without answering or closing it", () => {
    const onAnswer = vi.fn();
    const onClose = vi.fn();
    const onStopRun = vi.fn();
    render(
      <QuestionDialog prompt="p" options={["A"]} onAnswer={onAnswer} onClose={onClose} onStopRun={onStopRun} />,
    );

    fireEvent.click(screen.getByTestId("dialog-stop-run"));

    expect(onStopRun).toHaveBeenCalledTimes(1);
    expect(onAnswer).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("reads in Chinese", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDialog toolName="t" onDecide={vi.fn()} onStopRun={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByTestId("dialog-stop-run")).toHaveAccessibleName("停止執行");
  });
});
