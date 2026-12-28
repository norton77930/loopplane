import { readFileSync } from "node:fs";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApprovalDock } from "../components/ApprovalDock";
import { QuestionDock } from "../components/QuestionDock";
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

describe("ApprovalDock tool input", () => {
  it("lists an object input one row per key, between the heading and the buttons", () => {
    render(
      <ApprovalDock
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
    const question = document.querySelector(".dock-head")!;
    const input = document.querySelector(".cowork-approval-input")!;
    const actions = document.querySelector(".dock-actions")!;
    expect(question.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(input.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("reads the runtime's key=value summary into rows", () => {
    render(
      <ApprovalDock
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
    render(<ApprovalDock toolName="t" input={'{"path": "a.md", "n": 2}'} onDecide={vi.fn()} />);

    expect(rows()).toEqual([
      ["path", "a.md"],
      ["n", "2"],
    ]);
  });

  it("shows anything else as one block of text", () => {
    render(<ApprovalDock toolName="t" input="just some words, not pairs" onDecide={vi.fn()} />);

    expect(rows()).toEqual([]);
    expect(document.querySelector(".cowork-approval-input")).toHaveTextContent("just some words, not pairs");
  });

  it("lists every key of a long input, each value in full, with nothing said to be cut", () => {
    const body = "This reply arrives a few words at a time. ".repeat(40);
    render(
      <ApprovalDock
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
    render(<ApprovalDock toolName="t" input={{ blob: "q".repeat(MAX_VALUE_CHARS + 7) }} onDecide={vi.fn()} />);

    expect(document.querySelector(".cowork-approval-input-omitted")).toHaveTextContent(
      "… 7 more characters not shown",
    );
  });

  it("says it in Traditional Chinese too", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDock toolName="t" input={{ blob: "q".repeat(MAX_VALUE_CHARS + 7) }} onDecide={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(document.querySelector(".cowork-approval-input-omitted")).toHaveTextContent("… 另有 7 個字元未顯示");
  });

  it("makes the scrolling input block reachable by keyboard and named", () => {
    render(<ApprovalDock toolName="t" input={{ a: 1 }} onDecide={vi.fn()} />);

    const block = screen.getByRole("group", { name: "What it will be given" });
    expect(block).toHaveAttribute("tabindex", "0");
    expect(block).toHaveClass("cowork-approval-input");
  });

  it("shows no input block when there is no input", () => {
    render(<ApprovalDock toolName="t" onDecide={vi.fn()} />);
    render(<ApprovalDock toolName="t" input="" onDecide={vi.fn()} />);

    expect(document.querySelector(".cowork-approval-input")).toBeNull();
  });

  it("keeps the buttons in view: only the input and the change scroll, each inside its own block", () => {
    const block = /\.cowork-approval-input\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    expect(block).toMatch(/max-height:\s*min\(40d?vh,\s*16rem\)/);
    expect(block).toMatch(/overflow-y:\s*auto/);
    expect(block).not.toMatch(/overflow-y:\s*(visible|hidden)/);
    const diff = /\.dock-diff\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    expect(diff).toMatch(/max-height:/);
    expect(diff).toMatch(/overflow:\s*auto/);
  });
});

describe("ApprovalDock: the file and the change, before any press", () => {
  const edit = { path: "apps/desktop/sidecar/restore.py", old_string: "os.replace(tmp, target)", new_string: "for attempt in range(5):\n    os.replace(tmp, target)" };

  it("keeps the whole path in reading order, to hand when a narrow window shortens it", () => {
    render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

    const path = screen.getByText("apps/desktop/sidecar/restore.py");
    expect(path.tagName).toBe("BDI");
    expect(path).toHaveAttribute("dir", "ltr");
    expect(path.parentElement).toHaveAttribute("title", "apps/desktop/sidecar/restore.py");
  });

  describe("a path cut short in a short, narrow window", () => {
    const path = "apps/desktop/sidecar/restore.py";

    // jsdom lays nothing out, so the window and the two widths of the path are set here.
    function room({ short, width, needs }: { short: boolean; width: number; needs: number }) {
      window.matchMedia = ((query: string) => ({
        matches: short && query === "(max-width: 899px) and (max-height: 720px)",
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      })) as unknown as typeof window.matchMedia;
      const size = (value: number) => ({
        configurable: true,
        get(this: HTMLElement) {
          return this.classList.contains("dock-path-text") ? value : 0;
        },
      });
      Object.defineProperty(HTMLElement.prototype, "clientWidth", size(width));
      Object.defineProperty(HTMLElement.prototype, "scrollWidth", size(needs));
    }

    afterEach(() => {
      delete (window as { matchMedia?: unknown }).matchMedia;
      delete (HTMLElement.prototype as { clientWidth?: number }).clientWidth;
      delete (HTMLElement.prototype as { scrollWidth?: number }).scrollWidth;
    });

    const button = () => screen.queryByRole("button", { name: path });

    it("is a button that shows the whole path, and the short one again", () => {
      room({ short: true, width: 200, needs: 400 });
      render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

      expect(button()).toHaveAttribute("aria-expanded", "false");
      fireEvent.click(button()!);
      expect(button()).toHaveAttribute("aria-expanded", "true");
      fireEvent.click(button()!);
      expect(button()).toHaveAttribute("aria-expanded", "false");
    });

    it("starts closed for each new request", () => {
      room({ short: true, width: 200, needs: 400 });
      const view = render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);
      fireEvent.click(button()!);

      view.rerender(<ApprovalDock toolName="edit_file" input={{ ...edit }} onDecide={vi.fn()} />);

      expect(button()).toHaveAttribute("aria-expanded", "false");
    });

    it("stays plain text when it fits", () => {
      room({ short: true, width: 400, needs: 400 });
      render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

      expect(screen.getByText(path)).toBeInTheDocument();
      expect(button()).not.toBeInTheDocument();
    });

    it("stays plain text in any other window, where it wraps", () => {
      room({ short: false, width: 200, needs: 400 });
      render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

      expect(button()).not.toBeInTheDocument();
    });
  });

  it("shows the tool, what it does, the file and the change as a diff with its size", () => {
    render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

    expect(screen.getByText("edit_file")).toBeInTheDocument();
    expect(screen.getByText("This changes a file in your folder.")).toBeInTheDocument();
    expect(screen.getByText("apps/desktop/sidecar/restore.py")).toBeInTheDocument();
    expect(screen.getByText("+2 −1 lines")).toBeInTheDocument();
    const diff = screen.getByRole("group", { name: "Change" });
    const lines = Array.from(diff.querySelectorAll("[data-kind]")).map((line) => [
      line.getAttribute("data-kind"),
      line.textContent,
    ]);
    expect(lines).toEqual([
      ["remove", "- os.replace(tmp, target)"],
      ["add", "+ for attempt in range(5):"],
      ["add", "+     os.replace(tmp, target)"],
    ]);
  });

  it("states a removed or added line in its text as well as its colour", () => {
    render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

    const diff = screen.getByRole("group", { name: "Change" });
    expect(diff).toHaveTextContent("- os.replace(tmp, target)");
    expect(diff).toHaveTextContent("+ for attempt in range(5):");
  });

  it("reads a write as added lines", () => {
    render(<ApprovalDock toolName="write_file" input={{ path: "a.md", content: "one\ntwo" }} onDecide={vi.fn()} />);

    expect(screen.getByText("+2 −0 lines")).toBeInTheDocument();
  });

  it("lists the rows instead when the input carries no file change", () => {
    render(<ApprovalDock toolName="run_command" input={{ command: "pytest -x" }} onDecide={vi.fn()} />);

    expect(screen.queryByRole("group", { name: "Change" })).toBeNull();
    expect(rows()).toEqual([["command", "pytest -x"]]);
  });

  it("lists the rows when the change is too large to show whole, and says what was left out", () => {
    render(
      <ApprovalDock toolName="write_file" input={{ path: "a", content: "q".repeat(MAX_VALUE_CHARS + 7) }} onDecide={vi.fn()} />,
    );

    expect(screen.queryByRole("group", { name: "Change" })).toBeNull();
    expect(document.querySelector(".cowork-approval-input-omitted")).toHaveTextContent("… 7 more characters not shown");
  });

  it("makes the scrolling change reachable by keyboard", () => {
    render(<ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />);

    expect(screen.getByRole("group", { name: "Change" })).toHaveAttribute("tabindex", "0");
  });

  it("reads in Traditional Chinese", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDock toolName="edit_file" input={edit} onDecide={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByText("+2 −1 行")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "變更" })).toBeInTheDocument();
    expect(screen.getByText("檔案")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/This changes|File|lines/);
  });
});

describe("ApprovalDock: the four decisions", () => {
  const names = () => screen.getAllByRole("button").map((button) => button.textContent);

  it("sets Allow, Allow for this conversation, Deny and Stop run side by side, in that order", () => {
    render(<ApprovalDock toolName="t" onDecide={vi.fn()} onStopRun={vi.fn()} />);

    expect(names()).toEqual(["Allow", "Allow for this conversation", "Deny", "Stop run"]);
  });

  it("allows once", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="t" onDecide={onDecide} onStopRun={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Allow" }));

    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith({ allow: true, scope: "once" });
  });

  it("allows for the conversation", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="t" onDecide={onDecide} onStopRun={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Allow for this conversation" }));

    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith({ allow: true, scope: "session" });
  });

  it("denies", () => {
    const onDecide = vi.fn();
    render(<ApprovalDock toolName="t" onDecide={onDecide} onStopRun={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Deny" }));

    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith({ allow: false });
  });

  it("stops the run without deciding", () => {
    const onDecide = vi.fn();
    const onStopRun = vi.fn();
    render(<ApprovalDock toolName="t" onDecide={onDecide} onStopRun={onStopRun} />);

    const stop = screen.getByRole("button", { name: "Stop run" });
    expect(stop).toHaveAttribute("type", "button");
    expect(stop).toBeEnabled();
    fireEvent.click(stop);

    expect(onStopRun).toHaveBeenCalledTimes(1);
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("marks Stop run as the danger action, as an enabled button", () => {
    render(<ApprovalDock toolName="t" onDecide={vi.fn()} onStopRun={vi.fn()} />);

    expect(screen.getByRole("button", { name: "Stop run" })).toHaveClass("dock-stop");
    expect(/\.dock-stop\s*\{([^}]*)\}/.exec(styles)?.[1]).toMatch(/color:\s*var\(--err\)/);
  });

  it("offers no remembered answer for a tool whose answer is never remembered", () => {
    render(<ApprovalDock toolName="t" offerSessionScope={false} onDecide={vi.fn()} onStopRun={vi.fn()} />);

    expect(names()).toEqual(["Allow", "Deny", "Stop run"]);
  });

  it("draws Stop run only for a host that passes onStopRun", () => {
    render(<ApprovalDock toolName="t" onDecide={vi.fn()} />);

    expect(screen.queryByRole("button", { name: "Stop run" })).toBeNull();
  });

  it("reads in Chinese even when the host's map has none of the keys", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDock toolName="run_command" onDecide={vi.fn()} onStopRun={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByRole("group", { name: "核可要求" })).toBeInTheDocument();
    expect(names()).toEqual(["允許一次", "這個對話都允許", "拒絕", "停止執行"]);
    expect(document.body.textContent).not.toMatch(/Allow|Deny|Let LoopPlane|This runs|Stop run/);
  });
});

describe("ApprovalDock: focus moves in and returns", () => {
  function Around({ children }: { children?: ReactNode }) {
    return (
      <>
        <button type="button">Composer</button>
        {children}
        <button type="button">Transcript</button>
      </>
    );
  }
  const composer = () => screen.getByRole("button", { name: "Composer" });
  const block = () => screen.getByTestId("approval");

  it("moves focus into the block when it appears, without choosing for the person", () => {
    const onDecide = vi.fn();
    const { rerender } = render(<Around />);
    composer().focus();

    rerender(
      <Around>
        <ApprovalDock toolName="t" onDecide={onDecide} />
      </Around>,
    );

    expect(block().contains(document.activeElement)).toBe(true);
    // Focus is on the block itself, so a key typed a moment ago in the composer
    // (Space, Enter) cannot press Allow.
    expect(document.activeElement).toBe(block());
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("is not a dialog: it takes no backdrop and holds no one in", () => {
    render(
      <Around>
        <ApprovalDock toolName="t" onDecide={vi.fn()} onStopRun={vi.fn()} />
      </Around>,
    );

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(block()).not.toHaveAttribute("aria-modal");
    expect(document.querySelector(".modal-backdrop")).toBeNull();
    // Tab past the last action reaches the rest of the page.
    screen.getByRole("button", { name: "Stop run" }).focus();
    pressTab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Transcript" }));
  });

  it("reaches all four actions with Tab alone", () => {
    render(
      <Around>
        <ApprovalDock toolName="write_file" input={{ path: "a", content: "x" }} onDecide={vi.fn()} onStopRun={vi.fn()} />
      </Around>,
    );

    const reached: string[] = [];
    for (let press = 0; press < 8; press += 1) {
      pressTab();
      const active = document.activeElement as HTMLElement;
      if (active.tagName === "BUTTON" && block().contains(active)) reached.push(active.textContent ?? "");
    }
    expect(reached).toEqual(["Allow", "Allow for this conversation", "Deny", "Stop run"]);
  });

  it.each([
    ["Allow", { allow: true, scope: "once" }],
    ["Allow for this conversation", { allow: true, scope: "session" }],
    ["Deny", { allow: false }],
  ])("returns focus to where it was when %s answers", (label, decision) => {
    const onDecide = vi.fn();
    const { rerender } = render(<Around />);
    composer().focus();
    rerender(
      <Around>
        <ApprovalDock toolName="t" onDecide={onDecide} />
      </Around>,
    );

    fireEvent.click(screen.getByRole("button", { name: label }));

    expect(onDecide).toHaveBeenCalledWith(decision);
    expect(document.activeElement).toBe(composer());
  });

  it("returns focus to where it was when the run is stopped from the block", () => {
    const { rerender } = render(<Around />);
    composer().focus();
    rerender(
      <Around>
        <ApprovalDock toolName="t" onDecide={vi.fn()} onStopRun={vi.fn()} />
      </Around>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Stop run" }));

    expect(document.activeElement).toBe(composer());
  });

  it("returns focus when the host takes the block away, as a stopped run does", () => {
    const { rerender } = render(<Around />);
    composer().focus();
    rerender(
      <Around>
        <ApprovalDock toolName="t" onDecide={vi.fn()} onStopRun={vi.fn()} />
      </Around>,
    );
    screen.getByRole("button", { name: "Deny" }).focus();

    rerender(<Around />);

    expect(document.activeElement).toBe(composer());
  });

  it("leaves focus alone when the person has moved on before the block goes", () => {
    const { rerender } = render(<Around />);
    composer().focus();
    rerender(
      <Around>
        <ApprovalDock toolName="t" onDecide={vi.fn()} />
      </Around>,
    );
    screen.getByRole("button", { name: "Transcript" }).focus();

    rerender(<Around />);

    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Transcript" }));
  });

  it("returns to the element a host names, and to its fallback when that is gone", () => {
    const named = document.createElement("button");
    const fallback = document.createElement("button");
    document.body.append(named, fallback);
    const { unmount } = render(<ApprovalDock toolName="t" onDecide={vi.fn()} returnFocus={named} />);
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(document.activeElement).toBe(named);
    unmount();

    named.remove();
    render(<ApprovalDock toolName="t" onDecide={vi.fn()} returnFocus={named} fallbackFocus={fallback} />);
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(document.activeElement).toBe(fallback);
    fallback.remove();
  });

  it("starts on Allow or Deny when a host asks, without reordering the buttons", () => {
    const onDecide = vi.fn();
    const { unmount } = render(<ApprovalDock toolName="t" onDecide={onDecide} initialFocus="deny" />);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Deny" }));
    unmount();
    render(<ApprovalDock toolName="t" onDecide={onDecide} initialFocus="allow" />);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Allow" }));
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("still reads Escape from inside the block as a denial, once, and returns focus", () => {
    const onDecide = vi.fn();
    const { rerender } = render(<Around />);
    composer().focus();
    rerender(
      <Around>
        <ApprovalDock toolName="t" onDecide={onDecide} />
      </Around>,
    );

    fireEvent.keyDown(document.activeElement!, { key: "Escape" });

    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith({ allow: false });
    expect(document.activeElement).toBe(composer());
  });

  it("does not read Escape pressed elsewhere on the page", () => {
    const onDecide = vi.fn();
    render(
      <Around>
        <ApprovalDock toolName="t" onDecide={onDecide} />
      </Around>,
    );

    fireEvent.keyDown(screen.getByRole("button", { name: "Transcript" }), { key: "Escape" });

    expect(onDecide).not.toHaveBeenCalled();
  });
});

describe("the live region of the docked block", () => {
  it("announces an approval that is waiting, naming the tool", async () => {
    render(<ApprovalDock toolName="write_file" input={{ path: "a.md", content: "x" }} onDecide={vi.fn()} />);

    const region = within(screen.getByTestId("approval")).getByRole("status");
    expect(region).toHaveAttribute("aria-live", "polite");
    await waitFor(() => expect(region).toHaveTextContent("Approval request: Let LoopPlane use write_file?"));
  });

  it("announces a question that is waiting, with its words", async () => {
    render(<QuestionDock prompt="Which file?" options={["A"]} onAnswer={vi.fn()} />);

    const region = within(screen.getByTestId("question")).getByRole("status");
    await waitFor(() => expect(region).toHaveTextContent("Question: Which file?"));
  });

  it("announces in Traditional Chinese", async () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ApprovalDock toolName="write_file" onDecide={vi.fn()} />
      </PresentationI18nProvider>,
    );

    await waitFor(() =>
      expect(within(screen.getByTestId("approval")).getByRole("status")).toHaveTextContent(
        "核可要求：要讓 LoopPlane 使用 write_file嗎？",
      ),
    );
  });

  it("is drawn before its text arrives, so a reader hears the change", () => {
    const { container } = render(<ApprovalDock toolName="t" onDecide={vi.fn()} />);

    expect(container.querySelector('[role="status"]')).not.toBeNull();
  });
});

describe("QuestionDock", () => {
  const send = () => screen.getByRole("button", { name: "Send" });

  it("says that more than one option may be chosen, and holds Send until one is", () => {
    const onAnswer = vi.fn();
    render(<QuestionDock prompt="Pick" options={["A", "B"]} onAnswer={onAnswer} />);

    expect(screen.getByText("Choose one or more")).toBeInTheDocument();
    expect(send()).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "A" }));
    expect(send()).toBeEnabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "A" }));
    expect(send()).toBeDisabled();
  });

  it("uses radio buttons when only one option may be chosen", () => {
    const onAnswer = vi.fn();
    render(<QuestionDock prompt="Pick" options={["A", "B"]} multiple={false} onAnswer={onAnswer} />);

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
    render(<QuestionDock prompt="Name it" options={[]} onAnswer={onAnswer} />);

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

  it("lets the keyboard reach a question only when it is too long for its place", () => {
    const { unmount } = render(<QuestionDock prompt="Pick" options={["A"]} onAnswer={vi.fn()} />);
    expect(screen.getByText("Pick")).not.toHaveAttribute("tabindex");
    unmount();

    vi.spyOn(Element.prototype, "scrollHeight", "get").mockReturnValue(400);
    render(<QuestionDock prompt="Pick a long one" options={["A"]} onAnswer={vi.fn()} />);

    expect(screen.getByText("Pick a long one", { selector: "p" })).toHaveAttribute("tabindex", "0");
    vi.restoreAllMocks();
  });

  it("reads in Chinese", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <QuestionDock prompt="選哪個" options={["A"]} onAnswer={vi.fn()} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByRole("group", { name: "問題" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "送出" })).toBeDisabled();
    expect(screen.getByText("可複選，請選擇一個或多個")).toBeInTheDocument();
  });

  describe("in the same block as an approval, and answerable by keyboard alone", () => {
    function Around({ children }: { children?: ReactNode }) {
      return (
        <>
          <button type="button">Composer</button>
          {children}
        </>
      );
    }
    const composer = () => screen.getByRole("button", { name: "Composer" });
    const block = () => screen.getByTestId("question");

    it("is drawn as the same kind of block: a named group, not a dialog", () => {
      render(<QuestionDock prompt="Pick" options={["A"]} onAnswer={vi.fn()} />);

      expect(screen.queryByRole("dialog")).toBeNull();
      expect(block()).toHaveClass("dock");
      expect(block()).not.toHaveAttribute("aria-modal");
      expect(document.querySelector(".modal-backdrop")).toBeNull();
    });

    // jsdom does not turn Space or Enter into a click, so each activation below is the click
    // those keys cause; the same path is driven with real keys in a browser by
    // scripts/capture-docked-keyboard.mjs.
    it("answers a choice: focus lands on the first option, Tab reaches Send, and focus goes back", () => {
      const onAnswer = vi.fn();
      const { rerender } = render(<Around />);
      composer().focus();
      rerender(
        <Around>
          <QuestionDock prompt="Pick" options={["A", "B"]} multiple={false} onAnswer={onAnswer} onStopRun={vi.fn()} />
        </Around>,
      );
      expect(document.activeElement).toBe(screen.getByRole("radio", { name: "A" }));

      (document.activeElement as HTMLElement).click(); // Space on the option
      pressTab();
      expect(document.activeElement).toBe(send());
      (document.activeElement as HTMLElement).click(); // Enter on Send

      expect(onAnswer).toHaveBeenCalledWith(["A"]);
      expect(document.activeElement).toBe(composer());
    });

    it("answers in words: the field holds focus, and Tab reaches Send and Stop run", () => {
      const onAnswer = vi.fn();
      const onStopRun = vi.fn();
      render(<QuestionDock prompt="Name it" options={[]} onAnswer={onAnswer} onStopRun={onStopRun} />);
      const field = screen.getByLabelText("Your answer");
      expect(document.activeElement).toBe(field);

      fireEvent.change(field, { target: { value: "Weekly" } });
      pressTab();
      expect(document.activeElement).toBe(send());
      pressTab();
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Stop run" }));
      pressTab(true);
      (document.activeElement as HTMLElement).click();

      expect(onAnswer).toHaveBeenCalledWith(["Weekly"]);
      expect(onStopRun).not.toHaveBeenCalled();
    });

    it("closes on Escape from inside, once, and returns focus", () => {
      const onClose = vi.fn();
      const { rerender } = render(<Around />);
      composer().focus();
      rerender(
        <Around>
          <QuestionDock prompt="Pick" options={["A"]} onAnswer={vi.fn()} onClose={onClose} />
        </Around>,
      );

      fireEvent.keyDown(document.activeElement!, { key: "Escape" });

      expect(onClose).toHaveBeenCalledTimes(1);
      expect(document.activeElement).toBe(composer());
    });

    it("does not hold focus: Tab past the last control leaves the block", () => {
      render(
        <>
          <QuestionDock prompt="Pick" options={["A"]} onAnswer={vi.fn()} onStopRun={vi.fn()} />
          <button type="button">After</button>
        </>,
      );

      screen.getByRole("button", { name: "Stop run" }).focus();
      pressTab();

      expect(block().contains(document.activeElement)).toBe(false);
    });

    it("ends the run from a question without answering or closing it", () => {
      const onAnswer = vi.fn();
      const onClose = vi.fn();
      const onStopRun = vi.fn();
      render(<QuestionDock prompt="p" options={["A"]} onAnswer={onAnswer} onClose={onClose} onStopRun={onStopRun} />);

      fireEvent.click(screen.getByRole("button", { name: "Stop run" }));

      expect(onStopRun).toHaveBeenCalledTimes(1);
      expect(onAnswer).not.toHaveBeenCalled();
      expect(onClose).not.toHaveBeenCalled();
    });

    it("draws Stop run only for a host that passes onStopRun", () => {
      render(<QuestionDock prompt="p" options={["A"]} onAnswer={vi.fn()} />);

      expect(screen.queryByRole("button", { name: "Stop run" })).toBeNull();
    });
  });
});
