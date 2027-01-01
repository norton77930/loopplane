import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn, type ActivityColumnProps } from "../components/ActivityColumn";
import { PresentationI18nProvider } from "../i18n/i18n";
import {
  approvalDecided,
  initialState,
  questionAnswered,
  reduce,
  runSettled,
  userPrompt,
  type ChatState,
  type RawEvent,
} from "../state/chat";

// Fixture events go through the real reducer, so what these tests read is what a host
// would show for the same stream.
const SENT = 1_000_000;
const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });
const text = (value: string) => ev("assistant-output-increment", { text: value });
const started = (id: string, name: string, input: Record<string, unknown> = {}) =>
  ev("tool-call-started", { call_id: id, tool_name: name, input });
const done = (id: string, output: string, seconds?: number) =>
  ev("tool-call-completed", {
    call_id: id,
    outcome: "success",
    outputs: output ? [{ kind: "text", text: output }] : [],
    ...(seconds === undefined ? {} : { duration_seconds: seconds }),
  });
const failed = (id: string, reason: string, seconds?: number) =>
  ev("tool-call-completed", {
    call_id: id,
    outcome: "failure",
    outputs: [],
    error: { category: "execution", reason },
    ...(seconds === undefined ? {} : { duration_seconds: seconds }),
  });
const ended = (reason: string, turns = 1) => ev("run-terminated", { reason, turns_taken: turns });

/** The state after a message sent at SENT and these events, one second apart. */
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

/** The run state as the column reads it out: its words, and the icon beside them. */
function runState() {
  const region = document.querySelector<HTMLElement>(".run-state")!;
  return { words: region.textContent, mark: region.querySelector(".state-mark")?.getAttribute("data-state"), region };
}

const GREP = ["apps/sidecar/restore.py:88: os.replace(tmp, target)", "apps/sidecar/restore.py:91: os.replace(a, b)", "tests/test_restore.py:12: os.replace"].join("\n");

describe("the run state in words", () => {
  const cases: [string, ChatState, string, string][] = [
    ["idle", initialState, "Ready", "idle"],
    ["replying", chatOf([text("I'll look")]), "Replying…", "streaming"],
    ["a tool running", chatOf([started("c1", "grep")]), "Running a tool", "tool"],
    [
      "an approval waiting",
      chatOf([started("c1", "write_file", { path: "a.py" }), ev("approval-requested", { request_id: "r1", call_id: "c1", tool_name: "write_file", input_summary: "" })]),
      "Waiting for your approval",
      "approval",
    ],
    [
      "a question waiting",
      chatOf([started("c1", "ask_user"), ev("question-asked", { request_id: "q1", questions: [{ text: "Which?", options: ["a", "b"] }] })]),
      "Waiting for your approval",
      "approval",
    ],
    ["a completed run", chatOf([text("done"), ended("natural-completion")]), "Completed", "completed"],
    ["a run you stopped", runSettled(chatOf([text("part")]), { reason: "cancelled", source: "stop", byUser: true, at: SENT + 9_000 }), "Stopped by you", "stopped"],
    ["a failed run", chatOf([ended("unrecoverable-error", 0)]), "Failed", "failed"],
    ["a run at a limit", chatOf([text("x"), ended("turn-budget-exhausted", 12)]), "Stopped at a limit", "limited"],
  ];

  it.each(cases)("says so for %s, with its own icon", (_name, chat, words, mark) => {
    show(chat);

    expect(runState().words).toContain(words);
    expect(runState().mark).toBe(mark);
  });

  it("gives replying, a tool running and waiting different words and different icons", () => {
    const seen = new Set<string>();
    for (const [name, chat] of cases.slice(1, 5)) {
      const { unmount } = show(chat);
      seen.add(`${runState().words}|${runState().mark}`);
      void name;
      unmount();
    }
    // Replying and a tool running share a colour, and waiting shares one with a limit; the
    // words and the icon are what tell them apart.
    expect(Array.from(seen).filter((entry) => !entry.startsWith("Waiting"))).toHaveLength(2);
    expect(new Set(Array.from(seen).map((entry) => entry.split("|")[1])).size).toBe(3);
  });

  it("is announced politely when it changes", () => {
    show(chatOf([text("hi")]));

    expect(runState().region).toHaveAttribute("aria-live", "polite");
  });

  it("speaks Traditional Chinese in zh-TW", () => {
    show(chatOf([started("c1", "grep")]), {}, "zh-TW");

    expect(runState().words).toContain("正在執行工具");
  });

  it("reads the elapsed time of a running run, and of a finished one", () => {
    const { unmount } = show(chatOf([started("c1", "grep")]));
    expect(screen.getByText("elapsed 0:49")).toBeInTheDocument();
    unmount();

    show(chatOf([text("x"), ended("natural-completion")]), { now: SENT + 99_000 });
    expect(screen.getByText("elapsed 0:02")).toBeInTheDocument();
  });

  it("shows no elapsed time for a conversation reopened from its record", () => {
    show({ ...initialState, status: "terminated", entries: [{ kind: "user", text: "old" }, { kind: "assistant", text: "reply" }, { kind: "terminated", reason: "natural-completion" }] });

    expect(screen.queryByText(/elapsed/)).toBeNull();
    expect(runState().words).toContain("Completed");
  });

  it("names the model beside the state when the host knows it", () => {
    show(chatOf([text("x")]), { model: "claude-sonnet-5-5" });

    expect(runState().words).toContain("claude-sonnet-5-5");
  });
});

const LEFT_OUT = "not searched, too long for this pattern: min.js:1, min.js:2";

describe("a tool entry", () => {
  it("shows purpose, target, time and result without being opened", () => {
    show(chatOf([started("c1", "grep", { pattern: "os.replace", path: "apps/sidecar" }), done("c1", GREP, 0.84)]));

    const entry = screen.getByTestId("tool-card");
    expect(entry).toHaveTextContent("grep");
    expect(entry).toHaveTextContent("os.replace in apps/sidecar");
    expect(entry).toHaveTextContent("840 ms");
    expect(entry).toHaveTextContent("3 matches in 2 files");
    expect(within(entry).queryByRole("region")).toBeNull();
    expect(within(entry).getByRole("button", { name: /grep/ })).toHaveAttribute("aria-expanded", "false");
  });

  it.each([
    ["read_file", { path: "a.py" }, Array.from({ length: 212 }, (_, i) => `line ${i}`).join("\n"), "212 lines"],
    ["read_file", { path: "a.py" }, "only line", "1 line"],
    ["glob_files", { pattern: "**/*.py" }, "a.py\nb.py", "2 files"],
    ["write_file", { path: "a.py", content: "x" }, "wrote 14 characters to a.py", "Wrote 14 characters"],
    ["edit_file", { path: "a.py" }, "edited a.py: replaced 1 occurrence", "Edited"],
    ["run_command", { command: "pytest -q" }, "collecting\n..........\n200 passed in 31.2s\n", "200 passed in 31.2s"],
    ["grep", { pattern: "zzz" }, "no matches for 'zzz'", "No matches"],
    ["grep", { pattern: "zzz" }, `${LEFT_OUT}\nno matches for 'zzz'`, LEFT_OUT],
    ["grep", { pattern: "a" }, `${LEFT_OUT}\na.py:1: a\na.py:2: a\nb.py:3: a`, "3 matches in 2 files"],
    ["grep", { pattern: "a", output_mode: "files_with_matches" }, `${LEFT_OUT}\na.py\nb.py`, "2 files"],
    ["web_search", { query: "zzz" }, "no results for 'zzz'", "No matches"],
    ["web_search", { query: "zzz" }, "no results for 'zzz' — https://example.com", "no results for 'zzz' — https://example.com"],
    ["publish_note", { title: "t" }, "Note published\nwith a second line", "Note published"],
    ["publish_note", { title: "t" }, "", "Done"],
  ])("reads the result of %s as one line (%#)", (name, input, output, line) => {
    show(chatOf([started("c1", name, input), done("c1", output, 0.2)]));

    expect(screen.getByTestId("tool-card").querySelector(".tool-status-text")).toHaveTextContent(line);
  });

  it("gives the error of a failed call", () => {
    show(chatOf([started("c1", "read_file", { path: "x" }), failed("c1", "cannot read x: no such file or directory", 0.1)]));

    const status = screen.getByTestId("tool-card").querySelector(".tool-status")!;
    expect(status).toHaveAttribute("data-state", "failure");
    expect(status).toHaveTextContent("cannot read x: no such file or directory");
  });

  it("says a denial is yours, and keeps the answer you gave", () => {
    const denied = approvalDecided(
      chatOf([started("c1", "write_file", { path: "a.py" }), failed("c1", "denied")]),
      { allow: false },
      "c1",
    );
    const answered = questionAnswered(chatOf([started("c2", "ask_user"), done("c2", "Weekly")]), ["Weekly"], "c2");

    const { unmount } = show(denied);
    expect(screen.getByTestId("tool-card").querySelector(".tool-status")).toHaveTextContent("Denied by you");
    unmount();
    show(answered);
    expect(screen.getByTestId("tool-card").querySelector(".tool-status")).toHaveTextContent("You answered: Weekly");
  });

  it("lets the host word the result of a call that did not complete", () => {
    const chat = chatOf([started("c1", "run_command", { command: "x" }), failed("c1", "stopped", 1)]);
    show(chat, { describeToolRow: () => ({ label: "Cancelled", mark: "stopped", result: null }) });

    const entry = screen.getByTestId("tool-card");
    expect(entry.querySelector(".tool-status-text")).toHaveTextContent("Cancelled");
    expect(entry.closest("li")!.querySelector(".state-mark")).toHaveAttribute("data-state", "stopped");
  });

  it("shows how long a running call has run against its limit, in words and a bar", () => {
    show(chatOf([started("c1", "run_command", { command: "pytest -x", timeout_seconds: 120 })]), { now: SENT + 48_000 });

    const entry = screen.getByTestId("tool-card");
    expect(entry).toHaveTextContent("47 s");
    expect(entry).toHaveTextContent("elapsed 47 s");
    expect(entry).toHaveTextContent("limit 120 s");
    const bar = within(entry).getByRole("progressbar");
    expect(bar).toHaveAttribute("aria-valuenow", "47");
    expect(bar).toHaveAttribute("aria-valuemax", "120");
    expect(entry.closest("li")!.querySelector(".state-mark")).toHaveAttribute("data-state", "tool");
  });

  it("names no limit the call did not give", () => {
    show(chatOf([started("c1", "run_command", { command: "pytest -x" })]));

    const entry = screen.getByTestId("tool-card");
    expect(entry).not.toHaveTextContent(/limit/);
    expect(within(entry).queryByRole("progressbar")).toBeNull();
    expect(entry.querySelector(".tool-status")).toHaveTextContent("running");
  });

  it("marks a call that waits for an approval", () => {
    const chat = chatOf([
      started("c1", "write_file", { path: "a.py", content: "x" }),
      ev("approval-requested", { request_id: "r1", call_id: "c1", tool_name: "write_file", input_summary: "" }),
    ]);
    show(chat);

    const entry = screen.getByTestId("tool-card");
    expect(entry).toHaveTextContent("waiting for approval");
    expect(entry.closest("li")!.querySelector(".state-mark")).toHaveAttribute("data-state", "approval");
  });

  it("does not leave a call spinning after its run has ended", () => {
    show(chatOf([started("c1", "run_command", { command: "x" }), ended("unrecoverable-error", 0)]));

    const entry = screen.getByTestId("tool-card");
    expect(entry.closest("li")!.querySelector(".state-mark")).toHaveAttribute("data-state", "stopped");
    expect(entry).toHaveTextContent("Interrupted");
  });

  it("says a call cut by a stop was cancelled, and how long it had run", () => {
    // The runtime never reports a result for a call its run was stopped under: the run ends
    // `cancelled` with the call still open, one second after the call began.
    show(chatOf([started("c1", "run_command", { command: "pytest" }), ended("cancelled")]));

    const entry = screen.getByTestId("tool-card");
    expect(entry.closest("li")!.querySelector(".state-mark")).toHaveAttribute("data-state", "stopped");
    expect(entry).toHaveTextContent("Cancelled");
    expect(entry).not.toHaveTextContent("Interrupted");
    expect(entry).toHaveTextContent("1.00 s");
  });

  it("says a cancelled call in zh-TW", () => {
    show(chatOf([started("c1", "run_command", { command: "pytest" }), ended("cancelled")]), {}, "zh-TW");

    expect(screen.getByTestId("tool-card")).toHaveTextContent("已取消");
  });

  it("asks the host to word a call a stop cut, saying that it was cut by a stop", () => {
    const describeToolRow = vi.fn(() => ({ label: "host word" }));
    show(chatOf([started("c1", "run_command", { command: "pytest" }), ended("cancelled")]), { describeToolRow });

    expect(describeToolRow).toHaveBeenCalledWith(expect.objectContaining({ callId: "c1" }), { cancelled: true });
  });

  it("does not show a call of an earlier, stopped run as running in the next run", () => {
    let chat = userPrompt(initialState, "first", 0);
    chat = reduce(chat, started("c1", "run_command", { command: "x" }), 1_000);
    chat = runSettled(chat, { reason: "cancelled", source: "stop", byUser: true, at: 2_000 });
    chat = userPrompt(chat, "second", 60_000);
    show(chat, { now: 120_000 });

    const entry = screen.getByTestId("tool-card");
    expect(entry.closest("li")!.querySelector(".state-mark")).toHaveAttribute("data-state", "stopped");
    expect(entry).toHaveTextContent("Interrupted");
    expect(entry).not.toHaveTextContent(/119/);
    expect(entry).not.toHaveTextContent(/elapsed/);
  });

  it("opens in place to the whole input and output, and closes again", () => {
    const long = "x".repeat(300);
    show(chatOf([started("c1", "grep", { pattern: "os.replace", path: "apps/sidecar" }), done("c1", `${GREP}\n${long}`, 0.84)]));
    const entry = screen.getByTestId("tool-card");

    fireEvent.click(within(entry).getByRole("button", { name: /grep/ }));

    expect(within(entry).getByRole("button", { name: /grep/ })).toHaveAttribute("aria-expanded", "true");
    const detail = within(entry).getByRole("region", { name: "grep tool details" });
    expect(within(detail).getByText("pattern")).toBeInTheDocument();
    expect(within(detail).getByText("apps/sidecar")).toBeInTheDocument();
    expect(detail).toHaveTextContent(long);
    // Opened where it was: still the same entry in the same timeline.
    expect(screen.getAllByTestId("tool-card")).toHaveLength(1);

    fireEvent.click(within(entry).getByRole("button", { name: /grep/ }));
    expect(within(entry).queryByRole("region")).toBeNull();
  });

  it("lists the entries in the order the calls started, one each", () => {
    show(chatOf([started("c1", "grep", { pattern: "a" }), done("c1", "a:1: x", 0.1), started("c2", "read_file", { path: "b" }), done("c2", "l", 0.1)]));

    const names = screen.getAllByTestId("tool-card").map((entry) => entry.querySelector(".tool-name")?.textContent);
    expect(names).toEqual(["grep", "read_file"]);
  });

  it("speaks zh-TW for the words it adds, and keeps the tool's own name", () => {
    show(chatOf([started("c1", "grep", { pattern: "os.replace", path: "apps/sidecar" }), done("c1", GREP, 0.84)]), {}, "zh-TW");

    const entry = screen.getByTestId("tool-card");
    expect(entry).toHaveTextContent("grep");
    expect(entry).toHaveTextContent("os.replace 於 apps/sidecar");
    expect(entry).toHaveTextContent("2 個檔案中 3 處符合");
  });
});

describe("files the run touched", () => {
  it("lists what was read and what was changed, once each, and what waits for approval", () => {
    show(
      chatOf([
        started("c1", "read_file", { path: "apps/a.py" }),
        done("c1", "x", 0.1),
        started("c2", "read_file", { path: "apps/b.py" }),
        done("c2", "x", 0.1),
        started("c3", "edit_file", { path: "apps/b.py" }),
        done("c3", "edited apps/b.py: replaced 1 occurrence", 0.1),
        started("c4", "write_file", { path: "apps/c.py", content: "x" }),
        ev("approval-requested", { request_id: "r1", call_id: "c4", tool_name: "write_file", input_summary: "" }),
      ]),
    );

    const files = screen.getByRole("region", { name: "Files touched" });
    const rows = within(files).getAllByRole("listitem").map((row) => row.textContent);
    expect(rows).toEqual(["apps/a.pyread", "apps/b.pychanged", "apps/c.pywaiting for approval"]);
  });

  it("leaves out a file nothing was done to", () => {
    show(chatOf([started("c1", "write_file", { path: "x.py", content: "y" }), failed("c1", "denied")]));

    expect(screen.queryByRole("region", { name: "Files touched" })).toBeNull();
  });

  it("names no list when the run used no tools", () => {
    show(chatOf([text("hi"), ended("natural-completion")]));

    expect(screen.queryByRole("region", { name: "Files touched" })).toBeNull();
    expect(screen.getByText("This run used no tools.")).toBeInTheDocument();
  });
});

describe("the seams other parts of the column fill", () => {
  it("draws a waiting block first, a run ending after the timeline, and the inspection last, under the scrolling body", () => {
    show(chatOf([started("c1", "grep", { pattern: "a" }), done("c1", "a:1: x", 0.1)]), {
      top: <p>waiting block</p>,
      ending: <p>run ending</p>,
      children: <p>inspection</p>,
    });

    const body = document.querySelector(".activity-body")!;
    const order = ["waiting block", screen.getByTestId("tool-card").textContent!.slice(0, 4), "run ending"];
    const positions = order.map((part) => body.textContent!.indexOf(part));
    expect(positions.every((position) => position >= 0)).toBe(true);
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    // The inspection is the foot of the column: it follows the body and never scrolls with it.
    expect(body).not.toHaveTextContent("inspection");
    expect(screen.getByText("inspection")).toBe(body.nextElementSibling);
  });

  it("offers an artifact reference to attach", () => {
    const onAttach = vi.fn();
    const chat = chatOf([
      started("c1", "publish_note", {}),
      ev("tool-call-completed", { call_id: "c1", outcome: "success", artifact_reference: "artifact://note-1", outputs: [] }),
    ]);
    show(chat, { onAttachReference: onAttach });

    fireEvent.click(screen.getByRole("button", { name: "Attach reference" }));
    expect(onAttach).toHaveBeenCalledWith("artifact://note-1");
  });

  it("says what the column is for before there is anything to show", () => {
    show(initialState);

    expect(screen.getByText(/Tool calls, approvals and their results appear here/)).toBeInTheDocument();
  });
});

describe("a host that words its outcomes", () => {
  it("keeps its word as the status and gives the result beside it", () => {
    show(chatOf([started("c1", "run_command", { command: "pytest" }), done("c1", "…\n200 passed in 31.2s", 31)]), {
      describeToolRow: () => ({ label: "Completed" }),
    });

    const entry = screen.getByTestId("tool-card");
    expect(entry.querySelector(".tool-status-text")!.textContent).toBe("Completed");
    expect(entry.querySelector(".tool-result")!.textContent).toBe("200 passed in 31.2s");
  });

  it("has only the word when the call returned nothing", () => {
    show(chatOf([started("c1", "write_file", { path: "a" }), done("c1", "", 0.1)]), { describeToolRow: () => ({ label: "Completed" }) });

    expect(screen.getByTestId("tool-card").querySelector(".tool-result")).toBeNull();
  });
});

describe("keeping the current entry in view", () => {
  /** A scrolling box with a fixed height that its content (the stubbed scrollHeight) outgrows. */
  function measured(body: HTMLElement, scrollHeight: number, newestTop = scrollHeight - 60) {
    Object.defineProperty(body, "scrollHeight", { value: scrollHeight, configurable: true });
    Object.defineProperty(body, "clientHeight", { value: 200, configurable: true });
    Object.defineProperty(body, "scrollTop", { value: 0, writable: true, configurable: true });
    // jsdom lays nothing out: say where the newest timeline entry sits in the body.
    vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockImplementation(function (this: HTMLElement) {
      return this.matches(".timeline > li:last-child") ? newestTop : 0;
    });
  }

  afterEach(() => {
    vi.restoreAllMocks();
  });

  const running = [started("c1", "grep", { pattern: "x" }), done("c1", GREP), started("c2", "run_command", { command: "pytest" })];

  it("scrolls the column to its newest entry as entries arrive, so a running call is not left under the foot", () => {
    const view = show(chatOf(running.slice(0, 2)));
    const body = document.querySelector<HTMLElement>(".activity-body")!;
    measured(body, 900);

    view.rerender(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
        <ActivityColumn chat={chatOf(running)} now={SENT + 49_000} />
      </PresentationI18nProvider>,
    );

    expect(body.scrollTop).toBe(900);
  });

  it("shows the newest entry whole under the head when the column is too short for it and what follows", () => {
    const view = show(chatOf(running.slice(0, 2)));
    const body = document.querySelector<HTMLElement>(".activity-body")!;
    // The newest entry starts at 660; the files after it make the end of the column 240 further on,
    // more than the 200 the column shows, so the end of the column would cut the entry's top.
    measured(body, 900, 660);

    view.rerender(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
        <ActivityColumn chat={chatOf(running)} now={SENT + 49_000} />
      </PresentationI18nProvider>,
    );

    expect(body.scrollTop).toBeGreaterThan(640);
    expect(body.scrollTop).toBeLessThanOrEqual(660);

    // Landing there is still following: the next entry moves it on.
    fireEvent.scroll(body);
    measured(body, 1100, 900);
    body.scrollTop = 650;
    view.rerender(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
        <ActivityColumn chat={chatOf([...running, done("c2", GREP)])} now={SENT + 50_000} />
      </PresentationI18nProvider>,
    );
    expect(body.scrollTop).toBeGreaterThan(880);
  });

  it("leaves the column where the person scrolled it", () => {
    const view = show(chatOf(running.slice(0, 2)));
    const body = document.querySelector<HTMLElement>(".activity-body")!;
    measured(body, 900);
    body.scrollTop = 100;
    fireEvent.scroll(body);

    view.rerender(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
        <ActivityColumn chat={chatOf(running)} now={SENT + 49_000} />
      </PresentationI18nProvider>,
    );

    expect(body.scrollTop).toBe(100);
  });

  it("stays at the top while something waits for the person, so the approval is what is read", () => {
    const view = show(chatOf(running.slice(0, 2)), { top: <p>approval</p> });
    const body = document.querySelector<HTMLElement>(".activity-body")!;
    measured(body, 900);

    view.rerender(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
        <ActivityColumn chat={chatOf(running)} now={SENT + 49_000} top={<p>approval</p>} />
      </PresentationI18nProvider>,
    );

    expect(body.scrollTop).toBe(0);
  });

  it("goes back to the top when an approval arrives late in a run, and follows again after the answer", () => {
    const view = show(chatOf(running.slice(0, 2)));
    const body = document.querySelector<HTMLElement>(".activity-body")!;
    measured(body, 900);
    const draw = (part: Parameters<typeof chatOf>[0], top?: JSX.Element) =>
      view.rerender(
        <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
          <ActivityColumn chat={chatOf(part)} now={SENT + 49_000} top={top} />
        </PresentationI18nProvider>,
      );
    draw(running);
    expect(body.scrollTop).toBe(900);

    draw(running, <p>approval</p>);
    expect(body.scrollTop).toBe(0);

    // The browser reports that move as a scroll; the person did not scroll.
    fireEvent.scroll(body);
    draw([...running, done("c2", GREP)]);
    expect(body.scrollTop).toBe(900);
  });

  it("follows the entry again when the column is resized, as when the folded column is opened", () => {
    const observers: Array<() => void> = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: () => void) {
          observers.push(callback);
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      show(chatOf(running));
      const body = document.querySelector<HTMLElement>(".activity-body")!;
      measured(body, 900);

      observers.forEach((callback) => callback());

      expect(body.scrollTop).toBe(900);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
