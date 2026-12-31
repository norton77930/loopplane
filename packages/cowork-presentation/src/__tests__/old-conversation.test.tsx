import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { oldConversation } from "../__fixtures__/oldConversation";
import { ActivityColumn, type ActivityColumnProps } from "../components/ActivityColumn";
import { MessageList } from "../components/MessageList";
import { TranscriptNote, ReadOnlyStrip } from "../components/PastConversation";
import { ShellFrame } from "../components/ShellFrame";
import { PresentationI18nProvider } from "../i18n/i18n";
import { initialState, reduce, userPrompt, type ChatState, type ConversationEntry } from "../state/chat";
import { chatFromMessages } from "../state/storedMessages";

// Friday 18 December 2026, local time: what is on screen is in the reader's own time.
const LAST_DAY = new Date(2026, 11, 18);
const read = (locale: "en" | "zh-TW" = "en") => chatFromMessages(oldConversation(locale, LAST_DAY));

function screenOf(chat: ChatState, { locale = "en", ...column }: Partial<ActivityColumnProps> & { locale?: string } = {}) {
  return (
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      <ShellFrame
        rail={<nav />}
        conversationPanel={null}
        conversationPanelOpen={false}
        activity={<ActivityColumn chat={chat} {...column} />}
      >
        <MessageList entries={chat.entries} />
      </ShellFrame>
    </PresentationI18nProvider>
  );
}

const show = (chat: ChatState, options?: Parameters<typeof screenOf>[1]) => render(screenOf(chat, options));
const transcript = () => screen.getByTestId("messages");
const column = () => document.querySelector<HTMLElement>(".activity-column")!;
const times = (root: HTMLElement) => Array.from(root.querySelectorAll("time"), (time) => time.textContent);
const headings = () => Array.from(column().querySelectorAll(".tool-run h3"), (heading) => heading.textContent);
const shownRun = () => column().querySelector("[aria-current]")?.querySelector("h3")?.textContent;
const usedTools = () => Array.from(transcript().querySelectorAll<HTMLElement>(".used-tools"));

/** One more run, as it is while it is written: its message, a tool and a reply. */
function carriedOn(chat: ChatState): ChatState {
  return [
    { type: "tool-call-started", payload: { call_id: "new-1", tool_name: "grep", input: { pattern: "vite" } } },
    { type: "tool-call-completed", payload: { call_id: "new-1", outcome: "success", outputs: [{ kind: "text", text: "a.py:1: x" }] } },
    { type: "assistant-output-increment", payload: { text: "And now this." } },
  ].reduce<ChatState>((state, event) => reduce(state, event), userPrompt(chat, "Go on", new Date(2026, 11, 18, 10, 5).getTime()));
}

describe("the transcript of a conversation read from its records", () => {
  it.each([
    ["en", ["Thu, Dec 17 14:32", "14:41", "14:43", "Fri, Dec 18 09:12"]],
    ["zh-TW", ["12月17日 週四 14:32", "14:41", "14:43", "12月18日 週五 09:12"]],
  ] as const)("says when each message was said, with the day where it changes (%s)", (locale, expected) => {
    show(read(locale), { locale });

    expect(times(transcript())).toEqual(expected);
    expect(transcript().querySelector("time")).toHaveAttribute("datetime", new Date(2026, 11, 17, 14, 32).toISOString());
  });

  it("leaves one line for all the tools of a run", () => {
    show(read());

    expect(usedTools().map((line) => line.textContent)).toEqual(["used 3 tools", "used 3 tools"]);
  });

  it("says which run did not end well, and nothing about one that did", () => {
    show(read());

    expect(Array.from(transcript().querySelectorAll(".run-ended"), (line) => [line.getAttribute("data-state"), line.textContent])).toEqual([
      ["stopped", "Stopped: the reply above is not complete."],
      ["failed", "Failed: an error ended this run before a reply was written."],
    ]);
  });

  it.each([
    ["stopped", true, "已停止：上面的回覆沒有寫完。"],
    ["stopped", false, "已停止：沒有產生回覆。"],
    ["failed", true, "失敗：這次執行因錯誤而停止，上面的回覆沒有寫完。"],
    ["failed", false, "失敗：這次執行因錯誤而停止，沒有產生回覆。"],
    ["limited", true, "已達上限而停止：上面的回覆可能沒有寫完。"],
    ["limited", false, "已達上限而停止：沒有產生回覆。"],
    ["cut-off", true, "沒有跑完：這次執行中途中斷，上面的回覆沒有寫完。"],
    ["cut-off", false, "沒有跑完：這次執行中途中斷，沒有產生回覆。"],
    ["not-over", true, "還沒結束：讀取時，這次執行還在進行。"],
    ["not-over", false, "還沒結束：讀取時，這次執行還在進行。"],
  ] as const)("words a run that was %s (with a reply: %s)", (ending, replied, words) => {
    const entries: ConversationEntry[] = [{ kind: "user", text: "go", at: 0 }, { kind: "past-ending", ending, replied }];
    show({ ...initialState, entries }, { locale: "zh-TW" });

    expect(screen.getByText(words)).toBeInTheDocument();
  });

  it.each([
    ["en", ["Picture (PNG)", "Attached file"]],
    ["zh-TW", ["圖片（PNG）", "附加的檔案"]],
  ] as const)("names a picture and a file that kept no name (%s)", (locale, expected) => {
    show(read(locale), { locale });

    expect(Array.from(transcript().querySelectorAll(".sent-files li"), (file) => file.textContent)).toEqual(expected);
  });
});

describe("the last run of a conversation read from its records failed (#81)", () => {
  const failed = { kind: "past-ending", ending: "failed", replied: false } as const;
  const list = (entries: ConversationEntry[], onRetryFailed?: () => void) =>
    render(<PresentationI18nProvider defaultLocale="en"><MessageList entries={entries} onRetryFailed={onRetryFailed} /></PresentationI18nProvider>);
  const retries = () => screen.queryAllByRole("button", { name: "Retry" });

  it("offers Retry on that line, and only there", () => {
    const onRetryFailed = vi.fn();
    list([{ kind: "user", text: "one" }, failed, { kind: "user", text: "two" }, failed], onRetryFailed);

    expect(retries()).toHaveLength(1);
    expect([...document.querySelectorAll(".run-ended")].pop()).toContainElement(retries()[0]!);
    fireEvent.click(retries()[0]!);
    expect(onRetryFailed).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["a message came after it", [{ kind: "user", text: "one" }, failed, { kind: "user", text: "two" }]],
    ["the person stopped it", [{ kind: "user", text: "one" }, { ...failed, ending: "stopped" }]],
    ["files went with the message", [{ kind: "user", text: "one", files: [{ kind: "file" }] }, failed]],
    ["the message had no text", [{ kind: "user", text: "" }, failed]],
  ] as [string, ConversationEntry[]][])("offers none when %s", (_why, entries) => {
    list(entries, () => undefined);

    expect(retries()).toEqual([]);
  });

  it("offers none where the message cannot be sent", () => {
    list([{ kind: "user", text: "one" }, failed]);

    expect(retries()).toEqual([]);
  });
});

describe("the tools of a conversation read from its records", () => {
  it("groups them by run under the run's full time, and says what the column holds", () => {
    show(read(), { past: "read", model: "sonnet" });

    expect(headings()).toEqual(["Thu, Dec 17 14:32", "Fri, Dec 18 09:12"]);
    expect(Array.from(column().querySelectorAll("section"), (group) => within(group).getAllByTestId("tool-card").length)).toEqual([3, 3]);
    expect(screen.getByText("Tools used in this conversation")).toBeInTheDocument();
    expect(column().querySelector(".run-state")).toBeNull();
    expect(column().querySelector(".files-touched")).toBeNull();
    expect(screen.queryByText("Ready")).toBeNull();
    expect(screen.queryByText("sonnet")).toBeNull();
  });

  it("says that a conversation used none, and nothing at all while it is not known", () => {
    const { rerender } = show(initialState, { past: "read" });
    expect(screen.getByText("No tools were used in this conversation.")).toBeInTheDocument();
    expect(screen.queryByText("Tools used in this conversation")).toBeNull();

    rerender(screenOf(initialState, { past: "unread" }));
    expect(column().querySelector(".activity-body")).toBeEmptyDOMElement();
    expect(column().querySelector(".activity-head")).toHaveTextContent(/^Activity$/);
  });

  it("words a call without a result by how its own run ended", () => {
    const call = (callId: string): ConversationEntry => ({ kind: "tool", callId, name: "grep", input: { pattern: "x" } });
    const entries: ConversationEntry[] = [
      { kind: "user", text: "one", at: 0 },
      call("c1"),
      { kind: "past-ending", ending: "stopped", replied: false },
      { kind: "user", text: "two", at: 60_000 },
      call("c2"),
      { kind: "past-ending", ending: "cut-off", replied: false },
      { kind: "user", text: "three", at: 120_000 },
      call("c3"),
      { kind: "past-ending", ending: "not-over", replied: false },
    ];
    show({ ...initialState, entries }, { past: "read" });

    expect(Array.from(column().querySelectorAll(".tool-status-text"), (word) => word.textContent)).toEqual(["Cancelled", "Interrupted", "No result yet"]);
  });
});

describe("from the transcript to the tools of a run", () => {
  it("opens the folded column, marks that run's group and takes the column there", () => {
    show(read(), { past: "read" });
    const body = column().querySelector<HTMLElement>(".activity-body")!;
    const first = body.querySelectorAll("section")[0]!;
    Object.defineProperty(first, "offsetTop", { value: 12 });
    body.scrollTop = 500;
    expect(shownRun()).toBeUndefined();

    fireEvent.click(usedTools()[0]!);

    expect(document.querySelector(".shell")).toHaveAttribute("data-activity-open", "true");
    expect(shownRun()).toBe("Thu, Dec 17 14:32");
    expect(body.scrollTop).toBe(12);

    // The person scrolled away and asks for the same run again.
    body.scrollTop = 500;
    fireEvent.click(usedTools()[0]!);
    expect(body.scrollTop).toBe(12);

    fireEvent.click(usedTools()[1]!);
    expect(shownRun()).toBe("Fri, Dec 18 09:12");
  });

  it("leaves no mark on another conversation, nor on the same one read again", () => {
    const { rerender } = show(read(), { past: "read" });
    fireEvent.click(usedTools()[0]!);
    expect(shownRun()).toBeDefined();

    rerender(screenOf(read(), { past: "read" }));

    expect(headings()).toHaveLength(2);
    expect(shownRun()).toBeUndefined();
  });
});

describe("carrying on in a conversation that was read", () => {
  it("adds the new run after the earlier ones and changes nothing of them, in transcript and column", () => {
    const before = read();
    const { rerender } = show(before);
    const runs = () => Array.from(transcript().children, (run) => run.outerHTML);
    const groups = () => Array.from(column().querySelectorAll("section.tool-run"), (group) => group.outerHTML);
    const [earlierRuns, earlierGroups] = [runs(), groups()];

    rerender(screenOf(carriedOn(before)));

    expect(runs().slice(0, -1)).toEqual(earlierRuns);
    expect(groups().slice(0, -1)).toEqual(earlierGroups);
    expect(times(transcript()).at(-1)).toBe("10:05");
    expect(headings().at(-1)).toBe("Fri, Dec 18 10:05");
    expect(screen.getByText("Replying…")).toBeInTheDocument();
  });

  it("puts how the new run ended after its group", () => {
    const chat = reduce(carriedOn(read()), { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    show(chat);

    const lists = column().querySelectorAll(".timeline");
    expect(within(lists[lists.length - 1] as HTMLElement).getByTestId("run-ending")).toBeInTheDocument();
    expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
  });
});

describe("a conversation without times", () => {
  it("draws neither time lines nor groups, and one tools line for each stretch of calls", () => {
    const tool = (callId: string): ConversationEntry => ({ kind: "tool", callId, name: "grep", outcome: "success", result: "a.py:1: x" });
    show({ ...initialState, entries: [{ kind: "user", text: "go" }, tool("c1"), { kind: "assistant", text: "Hm." }, tool("c2")] });

    expect(times(document.body)).toEqual([]);
    expect(usedTools()).toHaveLength(2);
    expect(headings()).toEqual([]);
    expect(column().querySelectorAll(".timeline")).toHaveLength(1);
    fireEvent.click(usedTools()[0]!);
    expect(shownRun()).toBeUndefined();
  });
});

describe("what stands in for the words of a conversation", () => {
  const draw = (node: JSX.Element, locale = "en") =>
    render(<PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>{node}</PresentationI18nProvider>);

  it("offers to read again what could not be read, as an alert", () => {
    let retried = 0;
    draw(<TranscriptNote kind="failed" onRetry={() => (retried += 1)} />);

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("This conversation could not be read just now");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(retried).toBe(1);
  });

  it.each([
    ["empty", "這段對話裡沒有任何訊息", "它開啟過，但沒有送出過訊息。"],
    ["not-stored", "這段對話的內容沒有保存", "這個伺服器不保存對話。"],
  ] as const)("tells %s apart, without an alert", (kind, title, line) => {
    draw(<TranscriptNote kind={kind} />, "zh-TW");

    expect(screen.getByRole("heading", { name: title })).toBeInTheDocument();
    expect(screen.getByText(line)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says what to do where nothing was kept", () => {
    let started = 0;
    draw(<ReadOnlyStrip onNewChat={() => (started += 1)} />, "zh-TW");

    expect(screen.getByRole("note")).toHaveTextContent(/^想繼續聊，請開始新對話。開始新對話$/);
    fireEvent.click(screen.getByRole("button", { name: "開始新對話" }));
    expect(started).toBe(1);
  });
});

describe("a conversation that was opened again for a message", () => {
  // Friday 25 December 2026, a week after what was said before.
  const AT = new Date(2026, 11, 25, 10, 5).getTime();
  const untimed = reduce(userPrompt(initialState, "Before"), { type: "assistant-output-increment", payload: { text: "Reply." } });
  const divider = () => transcript().querySelector(".message-reopened");
  const words = () => divider()?.textContent;

  it.each([
    ["en", "Opening this conversation. This can take a few seconds…"],
    ["zh-TW", "正在開啟這段對話，可能要幾秒鐘…"],
  ] as const)("says that it is being opened, over the message and in place of its time (%s)", (locale, line) => {
    const before = times(show(read(locale), { locale }).container.querySelector<HTMLElement>(".messages")!);
    cleanup();
    show(userPrompt(read(locale), "Go on", AT, undefined, "opening"), { locale });

    expect(words()).toBe(line);
    expect(times(transcript())).toEqual(before);
    expect(divider()!.nextElementSibling).toHaveTextContent("Go on");
  });

  it.each([
    ["en", { model: "claude-sonnet-5-5" }, "Opened again · Dec 25 10:05 · claude-sonnet-5-5"],
    ["zh-TW", { model: "claude-sonnet-5-5" }, "重新開啟 · 12月25日 10:05 · claude-sonnet-5-5"],
    ["en", { model: "claude-opus-5-5", before: "claude-sonnet-5-5" }, "Opened again · Dec 25 10:05\nNow with claude-opus-5-5, before claude-sonnet-5-5"],
    ["zh-TW", { model: "claude-opus-5-5", before: "claude-sonnet-5-5" }, "重新開啟 · 12月25日 10:05\n改由 claude-opus-5-5 回覆（原本是 claude-sonnet-5-5）"],
    // The server's own default answers: it has no name of its own.
    ["en", { model: null, before: "claude-sonnet-5-5" }, "Opened again · Dec 25 10:05\nNow with Default model, before claude-sonnet-5-5"],
    ["zh-TW", { model: null, before: "claude-sonnet-5-5" }, "重新開啟 · 12月25日 10:05\n改由 預設模型 回覆（原本是 claude-sonnet-5-5）"],
    ["en", { model: null }, "Opened again · Dec 25 10:05"],
    ["zh-TW", { model: null }, "重新開啟 · 12月25日 10:05"],
  ] as const)("says when it was opened and what answers now (%s, %o)", (locale, models, line) => {
    const { unmount } = show(userPrompt(read(locale), "Go on", AT, undefined, { at: AT, ...models }), { locale });
    expect(words()).toBe(line);
    // Stronger only where something is different from before.
    expect(divider()!.hasAttribute("data-changed")).toBe("before" in models);
    expect(divider()!.querySelector("time")).toHaveAttribute("datetime", new Date(AT).toISOString());
    unmount();

    // After a Stop in this tab the messages have no times, and the line is there all the same.
    show(userPrompt(untimed, "Go on", AT, undefined, { at: AT, ...models }), { locale });
    expect(words()).toBe(line);
    expect(divider()!.nextElementSibling).toHaveTextContent("Go on");
  });

  it("does not repeat the day on the next message", () => {
    const opened = userPrompt(read(), "Go on", AT, undefined, { at: AT, model: "m" });
    show(userPrompt(opened, "And then", AT + 60_000));

    expect(times(transcript()).slice(-2)).toEqual(["Dec 25 10:05", "10:06"]);
  });

  it("changes nothing where nothing was opened again", () => {
    show(userPrompt(read(), "Go on", AT));
    expect(divider()).toBeNull();
    expect(times(transcript()).at(-1)).toBe("Fri, Dec 25 10:05");
    cleanup();

    show(untimed);
    expect(divider()).toBeNull();
    expect(transcript().querySelector(".message-run")).toBeNull();
  });
});
