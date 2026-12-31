import { readFileSync } from "node:fs";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn, type ActivityColumnProps } from "../components/ActivityColumn";
import { MessageList } from "../components/MessageList";
import { PresentationI18nProvider } from "../i18n/i18n";
import { initialState, type ConversationEntry } from "../state/chat";

const styles = readFileSync("src/styles.css", "utf8");

type Tool = Extract<ConversationEntry, { kind: "tool" }>;
const tool = (extra: Partial<Tool> = {}): ConversationEntry => ({
  kind: "tool",
  callId: "c1",
  name: "publish_note",
  ...extra,
});

/** The activity column for a run that is still going, so an unfinished call reads as running. */
function Rows({ entries, ...props }: { entries: ConversationEntry[] } & Partial<ActivityColumnProps>) {
  return <ActivityColumn chat={{ ...initialState, status: "running", entries }} {...props} />;
}

function status() {
  return document.querySelector(".tool-status") as HTMLElement;
}

function inZh(entries: ConversationEntry[], props: Record<string, unknown> = {}) {
  return render(
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
      <Rows entries={entries} {...props} />
    </PresentationI18nProvider>,
  );
}

describe("tool row states", () => {
  it("reads a denial as the user's own, apart from a failure and without opening the row", () => {
    const { rerender } = render(<Rows entries={[tool({ outcome: "failure", denied: true })]} />);

    expect(status()).toHaveTextContent("Denied by you");
    expect(status()).toHaveAttribute("data-state", "denied");
    expect(status()).not.toHaveTextContent("failure");

    rerender(<Rows entries={[tool({ outcome: "failure" })]} />);
    expect(status()).toHaveTextContent("failure");
    expect(status()).toHaveAttribute("data-state", "failure");
  });

  it("gives a denial its own colour", () => {
    const failure = /\.tool-status\[data-state="failure"\]\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    const denied = /\.tool-status\[data-state="denied"\]\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";

    expect(denied).toMatch(/color:\s*var\(--denied\)/);
    expect(denied).not.toBe("");
    expect(denied).not.toBe(failure);
    expect(styles).toMatch(/--denied:/);
  });

  it("shows what the user answered on the row, with the full answer on hover", () => {
    const long = "A".repeat(200);
    render(<Rows entries={[tool({ name: "ask_user", outcome: "success", answer: [long] })]} />);

    expect(status()).toHaveTextContent(`You answered: ${long}`);
    expect(status()).toHaveAttribute("data-state", "answered");
    expect(status()).toHaveAttribute("title", `You answered: ${long}`);
    const text = status().querySelector(".tool-status-text")!;
    const rule = /\.tool-status-text\s*\{([^}]*)\}/.exec(styles)?.[1] ?? "";
    expect(text).toBeTruthy();
    expect(rule).toMatch(/text-overflow:\s*ellipsis/);
  });

  it("joins several answers", () => {
    render(<Rows entries={[tool({ name: "ask_user", outcome: "success", answer: ["A", "B"] })]} />);

    expect(status()).toHaveTextContent("You answered: A, B");
  });

  it("still shows a failure for a question that failed after it was answered", () => {
    render(<Rows entries={[tool({ name: "ask_user", outcome: "failure", answer: ["A"] })]} />);

    expect(status()).toHaveTextContent("failure");
  });
});

describe("opened tool row", () => {
  it("shows the input and the result in place of the call id", () => {
    render(
      <Rows
        entries={[
          tool({
            name: "todo_write",
            outcome: "success",
            input: { todos: [1, 2, 3], note: "x" },
            result: "Recorded 3 todos",
          }),
        ]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /todo_write/ }));

    const detail = screen.getByRole("region", { name: "todo_write tool details" });
    expect(within(detail).getByText("Input")).toBeInTheDocument();
    expect(within(detail).getByText("todos")).toBeInTheDocument();
    expect(detail.querySelector(".tool-io-row:first-child dd")?.textContent).toBe(
      JSON.stringify([1, 2, 3], null, 2),
    );
    expect(within(detail).getByText("Result")).toBeInTheDocument();
    expect(within(detail).getByText("Recorded 3 todos")).toBeInTheDocument();
    expect(detail).not.toHaveTextContent("c1");
  });

  it("shows every key and the whole of a long value, and says when a huge one is cut", () => {
    const body = "word ".repeat(400);
    render(
      <Rows
        entries={[tool({ input: { title: "t", body, tags: ["a"], overwrite: true, blob: "q".repeat(20_003) } })]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /publish_note/ }));

    const rows = Array.from(document.querySelectorAll(".tool-io-row"));
    expect(rows.map((row) => row.querySelector("dt")?.textContent)).toEqual([
      "title",
      "body",
      "tags",
      "overwrite",
      "blob",
    ]);
    expect(rows[1]!.querySelector("dd")?.textContent).toBe(body);
    expect(rows[4]!.querySelector(".tool-io-omitted")).toHaveTextContent("… 3 more characters not shown");
    expect(rows[1]!.querySelector(".tool-io-omitted")).toBeNull();
  });

  it("makes the scrolling input and result blocks reachable by keyboard and named", () => {
    const { rerender } = render(
      <Rows entries={[tool({ outcome: "success", input: { a: 1 }, result: "done" })]} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /publish_note/ }));

    const input = screen.getByRole("group", { name: "Input" });
    expect(input).toHaveAttribute("tabindex", "0");
    expect(input).toHaveClass("tool-io-rows");
    const text = screen.getByRole("group", { name: "Result" });
    expect(text).toHaveAttribute("tabindex", "0");
    expect(text).toHaveClass("tool-io-value");

    rerender(<Rows entries={[tool({ outcome: "success", input: { a: 1 } })]} />);
    expect(screen.queryByRole("group", { name: "Result" })).toBeNull();
  });

  it("omits the input section when the call had none, and says when a call returned nothing", () => {
    render(<Rows entries={[tool({ outcome: "success", input: {} })]} />);
    fireEvent.click(screen.getByRole("button", { name: /publish_note/ }));

    const detail = screen.getByRole("region", { name: "publish_note tool details" });
    expect(within(detail).queryByText("Input")).toBeNull();
    expect(within(detail).getByText("No output")).toBeInTheDocument();
  });

  it("does not say running in the detail of a step its run left open", () => {
    render(
      <ActivityColumn
        chat={{ ...initialState, status: "terminated", entries: [tool()] }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /publish_note/ }));

    const detail = document.querySelector(".tool-detail") as HTMLElement;
    expect(within(detail).getByText("No output")).toBeInTheDocument();
    expect(within(detail).queryByText("running")).toBeNull();
  });

  it("does not claim a result while the call is still running", () => {
    render(<Rows entries={[tool({ input: { title: "t" } })]} />);
    fireEvent.click(screen.getByRole("button", { name: /publish_note/ }));

    const detail = screen.getByRole("region", { name: "publish_note tool details" });
    expect(within(detail).queryByText("Result")).toBeNull();
    expect(within(detail).getByText("title")).toBeInTheDocument();
  });
});

describe("describeToolRow (096)", () => {
  const rowsOf = () => Array.from(document.querySelectorAll(".tool-status-text")).map((node) => node.textContent);

  it("shows the label the host returns and, in the opened detail, its reason", () => {
    const describeToolRow = vi.fn((record: Tool) => ({ label: `Host: ${record.name}`, reason: "Host reason text" }));
    render(
      <Rows
        entries={[tool({ name: "write_file", outcome: "failure", result: "raw runtime text" })]}
        describeToolRow={describeToolRow}
      />,
    );

    expect(describeToolRow).toHaveBeenCalledWith(expect.objectContaining({ callId: "c1", name: "write_file" }), { cancelled: false });
    expect(status()).toHaveTextContent("Host: write_file");
    expect(status()).not.toHaveTextContent("failure");
    expect(document.querySelector(".tool-reason")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /write_file/ }));
    const detail = screen.getByRole("region", { name: "write_file tool details" });
    expect(within(detail).getByText("Host reason text")).toBeInTheDocument();
  });

  it("shows no reason line when the host returns none", () => {
    render(
      <Rows
        entries={[tool({ outcome: "success", input: { a: 1 }, result: "done" })]}
        describeToolRow={() => ({ label: "Done" })}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /publish_note/ }));

    expect(status()).toHaveTextContent("Done");
    expect(document.querySelector(".tool-reason")).toBeNull();
  });

  describe("the result section of an opened row", () => {
    const failed = (extra: Partial<Tool> = {}) =>
      tool({ name: "write_file", outcome: "failure", input: { path: "a" }, result: "raw runtime text", ...extra });
    const open = () => {
      fireEvent.click(screen.getByRole("button", { name: /write_file/ }));
      return screen.getByRole("region", { name: "write_file tool details" });
    };

    it("leaves out the result section when the host returns result: null", () => {
      render(
        <Rows
          entries={[failed()]}
          describeToolRow={() => ({ label: "Host", reason: "Host reason text", result: null })}
        />,
      );
      const detail = open();

      expect(within(detail).getByText("Host reason text")).toBeInTheDocument();
      expect(within(detail).queryByText("Result")).toBeNull();
      expect(within(detail).queryByText("No output")).toBeNull();
      expect(detail).not.toHaveTextContent("raw runtime text");
      expect(within(detail).getByText("Input")).toBeInTheDocument();
    });

    it("shows the string the host returns in place of the recorded result", () => {
      render(
        <Rows entries={[failed()]} describeToolRow={() => ({ label: "Host", result: "Host result text" })} />,
      );
      const detail = open();

      expect(within(detail).getByText("Result")).toBeInTheDocument();
      expect(within(detail).getByText("Host result text")).toBeInTheDocument();
      expect(detail).not.toHaveTextContent("raw runtime text");
    });

    it("shows a host result for a row that recorded none", () => {
      render(
        <Rows
          entries={[failed({ result: undefined })]}
          describeToolRow={() => ({ label: "Host", result: "Host result text" })}
        />,
      );

      expect(within(open()).getByText("Host result text")).toBeInTheDocument();
    });

    it("shows the recorded result when the host's row has no result key", () => {
      render(<Rows entries={[failed()]} describeToolRow={() => ({ label: "Host", reason: "Why" })} />);
      const detail = open();

      expect(within(detail).getByText("Result")).toBeInTheDocument();
      expect(within(detail).getByText("raw runtime text")).toBeInTheDocument();
    });

    it("shows the recorded result when the prop is absent", () => {
      render(<Rows entries={[failed()]} />);
      const detail = open();

      expect(within(detail).getByText("Result")).toBeInTheDocument();
      expect(within(detail).getByText("raw runtime text")).toBeInTheDocument();
    });
  });

  it("keeps the words for a call that returned nothing, a failure, denied and outside the folder when the prop is absent", () => {
    render(
      <Rows
        showScopeRefusals
        entries={[
          tool({ callId: "a", outcome: "success" }),
          tool({ callId: "b", outcome: "failure" }),
          tool({ callId: "c", outcome: "failure", denied: true }),
          tool({ callId: "d", outcome: "failure", outOfScope: true }),
        ]}
      />,
    );

    expect(rowsOf()).toEqual(["Done", "failure", "Denied by you", "Outside the folder"]);
  });
});

describe("transcript in Traditional Chinese", () => {
  it("has no English left in the activity column's tool entries", () => {
    inZh([
      tool({ name: "read_file", outcome: "success", artifactReference: "artifact://a", input: { path: "a" }, result: "ok" }),
      tool({ callId: "c2", name: "publish_note", outcome: "failure", denied: true }),
      tool({ callId: "c3", name: "ask_user", outcome: "success", answer: ["A"] }),
      tool({ callId: "c4", name: "write_file" }),
      tool({ callId: "c5", name: "edit_file", outcome: "failure" }),
    ], { onAttachReference: () => undefined });

    expect(screen.getByText("1 行")).toBeInTheDocument();
    expect(screen.getByText("失敗")).toBeInTheDocument();
    expect(screen.getByText("執行中")).toBeInTheDocument();
    expect(screen.getByText("你已拒絕")).toBeInTheDocument();
    expect(screen.getByText("你回答：A")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "附加參照" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /read_file/ }));
    expect(screen.getByRole("region", { name: "read_file 工具詳細資料" })).toHaveTextContent("輸入");
    expect(screen.getByRole("region", { name: "read_file 工具詳細資料" })).toHaveTextContent("結果");
  });

  it("has no English left in a reasoning block, a message or the line that stands for the tools", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <MessageList
          entries={[
            { kind: "user", text: "hi" },
            { kind: "reasoning", text: "thinking text" },
            tool({ name: "read_file", outcome: "success" }),
            tool({ callId: "c2", name: "write_file" }),
            { kind: "assistant", text: "hello" },
          ]}
          onRegenerate={() => undefined}
        />
      </PresentationI18nProvider>,
    );

    expect(screen.getByText("思考過程")).toBeInTheDocument();
    expect(screen.getByText("用了 2 個工具")).toBeInTheDocument();
    expect(screen.getByRole("log", { name: "對話" })).toBeInTheDocument();
    expect(screen.getByLabelText("你的訊息")).toBeInTheDocument();
    expect(screen.getByLabelText("LoopPlane 的訊息")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "複製" }).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: /思考過程/ }));
    expect(screen.getByRole("region", { name: "思考內容" })).toBeInTheDocument();
  });
});
