// Reading an earlier conversation (ADR 0029 D1/D2, #105), through the real client, host and
// App over a stubbed network, so the calls counted here are the ones a browser would make.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { oldConversation } from "../../../../packages/cowork-presentation/src/__fixtures__/oldConversation";
import { ApiClient } from "../api/client";
import type { SessionMessagesView } from "../api/types";
import { App } from "../App";
import { ToastProvider } from "../components/Toast";
import { I18nProvider } from "../i18n/i18n";

const GOES_ON = "Your message goes on in this conversation. The cost starts from zero.";
const NOT_KEPT = "To go on, start a new chat.";
const CLOSED = oldConversation("en", new Date(2026, 11, 18)) as SessionMessagesView;
const EMPTY: SessionMessagesView = { open: false, running: false, stored: true, items: [] };

const at = (second: number) => new Date(Date.UTC(2026, 11, 18, 9, 0, second)).toISOString();
/** A conversation another tab holds, its one run at a tool. */
const UNDER_WAY: SessionMessagesView = {
  open: true,
  running: true,
  stored: true,
  items: [
    { position: 2, recorded_at: at(0), role: "user", blocks: [{ kind: "text", text: "look around" }] },
    {
      position: 3,
      recorded_at: at(5),
      role: "assistant",
      blocks: [
        { kind: "text", text: "Looking." },
        { kind: "tool-call", call_id: "c1", tool_name: "grep", input: { pattern: "x" } },
      ],
    },
  ],
};
const OPEN_IDLE: SessionMessagesView = {
  ...UNDER_WAY,
  running: false,
  items: [...UNDER_WAY.items, { position: 4, recorded_at: at(6), ended: "natural-completion", turns_taken: 1 }],
};

/** The same with a finished run before it. */
const SECOND_UNDER_WAY: SessionMessagesView = {
  ...UNDER_WAY,
  items: [
    { position: 0, recorded_at: at(-20), role: "user", blocks: [{ kind: "text", text: "hello" }] },
    { position: 1, recorded_at: at(-10), ended: "natural-completion", turns_taken: 1 },
    ...UNDER_WAY.items,
  ],
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

type Answer = Response | Promise<Response>;
const CONVERSATIONS = [
  ["old", "Alpha"],
  ["other", "Beta"],
];

/** The network: every call is kept, and a conversation's messages are what the test says. */
function network(messages: Record<string, () => Answer>, { events = () => json({}, 404) as Answer } = {}) {
  const calls: string[] = [];
  let sessions = CONVERSATIONS;
  const fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    calls.push(`${method} ${path}`);
    const messagesOf = /^\/v1\/sessions\/([^/]+)\/messages$/.exec(path)?.[1];
    if (messagesOf) return messages[messagesOf]?.() ?? json({}, 404);
    if (path.endsWith("/events")) return events();
    if (method === "GET" && path === "/v1/sessions") {
      return json(
        sessions.map(([session_id, label]) => ({ session_id, label, last_active_at: at(0), created_at: at(0), starred: false, model: null })),
      );
    }
    if (method === "POST" && path === "/v1/sessions") return json({ session_id: "new" });
    if (method === "DELETE") return json({ resolved: true });
    if (method === "PATCH" || path.endsWith("/cancel")) return json({ resolved: true });
    if (path === "/v1/models") return json([]);
    if (path.endsWith("/submit")) return new Promise<Response>(() => undefined);
    return json({}, 404);
  }) as typeof globalThis.fetch;
  return { fetch, calls, drop: (id: string) => (sessions = sessions.filter(([each]) => each !== id)) };
}

/** An event stream the test writes to. */
function eventStream() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (each) => void (controller = each) });
  return {
    answer: () => new Response(body, { status: 200 }),
    emit: (type: string, payload: unknown, second: number) =>
      controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ type, payload, occurred_at: at(second) })}\n\n`)),
    close: () => controller.close(),
  };
}

/** A promise the test settles by hand. */
function later() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => (resolve = done));
  return { promise, resolve };
}

const onUnauthorized = vi.fn();
function start(net: { fetch: typeof fetch }) {
  render(
    <I18nProvider>
      <ToastProvider>
        <App client={new ApiClient({ fetch: net.fetch })} onUnauthorized={onUnauthorized} />
      </ToastProvider>
    </I18nProvider>,
  );
}
const open = async (label: string) => fireEvent.click(await within(document.querySelector<HTMLElement>(".conversation-panel")!).findByText(label));
const composer = () => screen.queryByLabelText(/^(prompt|輸入訊息)$/);
const say = (text: string) => {
  fireEvent.change(composer()!, { target: { value: text } });
  fireEvent.submit(composer()!.closest("form")!);
};
const transcript = () => screen.getByTestId("messages");
const about = (calls: string[], id: string) => calls.filter((call) => call.includes(`/v1/sessions/${id}`));
const flush = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  onUnauthorized.mockClear();
  window.matchMedia = vi.fn().mockReturnValue({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }) as unknown as typeof window.matchMedia;
});

describe("a conversation the server does not hold open", () => {
  it("is read, not opened: its words, and nothing subscribed or sent", async () => {
    const net = network({ old: () => json(CLOSED) });
    start(net);
    await open("Alpha");

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    expect(transcript()).toHaveTextContent("The lockfile is updated and the build passes.");
    expect(composer()).toBeEnabled();
    await flush();
    expect(about(net.calls, "old").sort()).toEqual([
      "GET /v1/sessions/old/agent-controls",
      "GET /v1/sessions/old/messages",
    ]);
    expect(net.calls.filter((call) => call.startsWith("POST"))).toEqual([]);
  });

  it("offers to copy or fork a message but not to run it, and never says it has ended or is ready", async () => {
    start(network({ old: () => json(CLOSED) }));
    await open("Alpha");
    await screen.findByText(GOES_ON);

    expect(within(transcript()).getAllByRole("button", { name: "Copy" }).length).toBeGreaterThan(0);
    expect(within(transcript()).getAllByRole("button", { name: "Fork" }).length).toBeGreaterThan(0);
    expect(within(transcript()).queryByRole("button", { name: "Regenerate" })).toBeNull();
    expect(screen.queryByText("This conversation has ended and cannot take new messages.")).toBeNull();
    expect(screen.queryByText("Ready")).toBeNull();
    expect(screen.queryByText("Idle")).toBeNull();
    expect(screen.getByText("Tools used in this conversation")).toBeInTheDocument();
  });

  it("says that its last run is not over while that still ends, and asks no further", async () => {
    const net = network({ old: () => json({ ...UNDER_WAY, open: false }) });
    start(net);
    await open("Alpha");

    expect(await screen.findByText("Not over yet: this run was still going when this was read.")).toBeInTheDocument();
    expect(screen.getByText(GOES_ON)).toBeInTheDocument();
    expect(composer()).toBeEnabled();
    expect(screen.getByText("No result yet")).toBeInTheDocument();
    await flush();
    expect(net.calls.filter((call) => /old\/(messages|events)$/.test(call))).toEqual(["GET /v1/sessions/old/messages"]);
  });

  it.each([
    ["its button, where it was not kept", { ...EMPTY, stored: false }, NOT_KEPT, "Start a new chat"],
    ["the list", CLOSED, GOES_ON, "New conversation"],
  ])("leads to a new chat with the cursor in the composer, by %s", async (_how, view, words, button) => {
    start(network({ old: () => json(view) }));
    await open("Alpha");
    await screen.findByText(words);

    fireEvent.click(screen.getAllByRole("button", { name: button })[0]!);

    expect(composer()).toHaveFocus();
    expect(screen.queryByText(words)).toBeNull();
    expect(screen.getByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
  });

  it("keeps the message that was being written", async () => {
    start(network({ old: () => json(CLOSED) }));
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "half typed" } });
    await open("Alpha");
    await screen.findByText(GOES_ON);
    expect(composer()).toHaveValue("half typed");
    fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]!);

    expect(composer()).toHaveValue("half typed");
  });

  it("leaves what this device noted about it as it was", async () => {
    const notes = JSON.stringify({ old: { state: "failed", at: 5 } });
    sessionStorage.setItem("loopplane-conversation-notes", notes);
    start(network({ old: () => json(CLOSED) }));
    await open("Alpha");
    await screen.findByText(GOES_ON);
    await flush();

    expect(sessionStorage.getItem("loopplane-conversation-notes")).toBe(notes);
  });

  it("follows the language and stays while settings is open", async () => {
    start(network({ old: () => json(CLOSED) }));
    await open("Alpha");
    await screen.findByText(GOES_ON);

    const settings = screen.getByRole("button", { name: "Settings" });
    fireEvent.click(settings);
    fireEvent.click(settings);
    expect(screen.getByText(GOES_ON)).toBeVisible();
    expect(composer()).toBeVisible();

    fireEvent.change(screen.getByRole("combobox", { name: "language" }), { target: { value: "zh-TW" } });
    expect(await screen.findByText("送出後會接在這段對話後面，花費從零重新計算")).toBeInTheDocument();
    expect(transcript()).toHaveTextContent("圖片（PNG）");
    expect(transcript()).toHaveTextContent("已停止：上面的回覆沒有寫完。");
  });
});

describe("while a conversation is read", () => {
  it("shows that it loads, with nothing of the one before and no composer", async () => {
    start(network({ old: () => json(CLOSED), other: () => new Promise(() => undefined) }));
    await open("Alpha");
    await screen.findByText(GOES_ON);
    await open("Beta");

    expect(screen.getByTestId("skeleton")).toBeInTheDocument();
    expect(transcript()).not.toHaveTextContent("lockfile");
    expect(composer()).toBeNull();
    expect(screen.queryByText(GOES_ON)).toBeNull();
    expect(document.querySelector(".activity-body")).toBeEmptyDOMElement();
  });

  it("drops an answer that comes after another conversation was opened", async () => {
    const slow = later();
    start(network({ old: () => slow.promise, other: () => json(EMPTY) }));
    await open("Alpha");
    await open("Beta");
    await screen.findByText("Nothing was said in this conversation");

    slow.resolve(json(CLOSED));
    await flush();

    expect(screen.getByText("Nothing was said in this conversation")).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent("lockfile");
  });

  it.each([
    ["the words", () => json(CLOSED)],
    ["that it is open", () => json(UNDER_WAY)],
    ["a failure", () => json({}, 500)],
    ["that it is gone", () => json({}, 404)],
  ])("drops an answer (%s) that comes after a new chat was started", async (_what, answer) => {
    const slow = later();
    const net = network({ old: () => slow.promise });
    start(net);
    await open("Alpha");
    fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]!);
    slow.resolve(answer());
    await flush();

    expect(composer()).toBeEnabled();
    expect(screen.getByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("That conversation no longer exists.")).toBeNull();
    expect(net.calls).not.toContain("GET /v1/sessions/old/events");
  });
});

describe("a conversation that cannot be shown", () => {
  it("says so when it could not be read, and reads it again when asked", async () => {
    let answers = 0;
    start(network({ old: () => (++answers === 1 ? json({}, 500) : json(CLOSED)) }));
    await open("Alpha");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This conversation could not be read just now");
    expect(composer()).toBeNull();
    expect(screen.queryByText(GOES_ON)).toBeNull();
    expect(screen.queryByText("No tools were used in this conversation.")).toBeNull();

    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(answers).toBe(2);
  });

  it("asks to log in again when the token is refused", async () => {
    start(network({ old: () => json({}, 401) }));
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "half typed" } });
    await open("Alpha");

    await waitFor(() => expect(onUnauthorized).toHaveBeenCalledWith("half typed", []));
  });

  it("goes to a new chat when it is gone, says so, and takes it off the list", async () => {
    const net = network({ old: () => json({}, 404) });
    start(net);
    await screen.findByText("Alpha");
    net.drop("old");
    await open("Alpha");

    expect(await screen.findByText("That conversation no longer exists.")).toBeInTheDocument();
    expect(composer()).toBeEnabled();
    await waitFor(() => expect(screen.queryByText("Alpha")).toBeNull());
  });

  it("tells one in which nothing was said, and takes a message in it", async () => {
    start(network({ old: () => json(EMPTY) }));
    await open("Alpha");

    expect(await screen.findByText("Nothing was said in this conversation")).toBeInTheDocument();
    expect(screen.getByText("No tools were used in this conversation.")).toBeInTheDocument();
    expect(screen.getByText(GOES_ON)).toBeInTheDocument();
    expect(composer()).toBeEnabled();
    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "thread");
  });

  it("does not call it empty when the server keeps no conversations", async () => {
    start(network({ old: () => json({ ...EMPTY, stored: false }) }));
    await open("Alpha");

    expect(await screen.findByText("The content of this conversation was not kept")).toBeInTheDocument();
    expect(screen.queryByText("Nothing was said in this conversation")).toBeNull();
    expect(screen.queryByText("No tools were used in this conversation.")).toBeNull();
    expect(screen.getByRole("button", { name: "Start a new chat" })).toBeInTheDocument();
  });

  it("returns to a new chat when the one being read is deleted", async () => {
    start(network({ old: () => json(CLOSED) }));
    await open("Alpha");
    await screen.findByText(GOES_ON);

    const row = within(document.querySelector<HTMLElement>(".conversation-panel")!).getByText("Alpha").closest("li")!;
    fireEvent.click(within(row).getByRole("button", { name: "Conversation menu" }));
    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(composer()).toBeEnabled());
    expect(screen.queryByText(GOES_ON)).toBeNull();
  });
});

describe("a conversation another tab holds open", () => {
  it("keeps the composer and goes on from what was read, without repeating it", async () => {
    const stream = eventStream();
    start(network({ old: () => json(UNDER_WAY) }, { events: stream.answer }));
    await open("Alpha");
    await screen.findByText("Looking.");
    expect(composer()).toBeInTheDocument();
    expect(screen.queryByText(GOES_ON)).toBeNull();

    // What the stream still held of the time before the read.
    stream.emit("assistant-output-increment", { text: "Looking." }, 4);
    stream.emit("tool-call-started", { call_id: "c1", tool_name: "grep", input: { pattern: "x" } }, 6);
    // And what is new: the answer to the call that was read, and the reply.
    stream.emit("tool-call-completed", { call_id: "c1", outcome: "success", outputs: [{ kind: "text", text: "a.py:1: x" }] }, 7);
    stream.emit("assistant-output-increment", { text: "Found it." }, 8);

    expect(await screen.findByText("Found it.")).toBeInTheDocument();
    expect(screen.getAllByText("Looking.")).toHaveLength(1);
    expect(screen.getAllByTestId("tool-card")).toHaveLength(1);
    expect(screen.getByTestId("tool-card")).toHaveAttribute("data-state", "success");
  });

  it("does not repeat what was read when the connection is retried", async () => {
    const stream = eventStream();
    let connections = 0;
    start(network({ old: () => json(OPEN_IDLE) }, { events: () => (++connections === 1 ? json({}, 502) : stream.answer()) }));
    await open("Alpha");
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    stream.emit("assistant-output-increment", { text: "Looking." }, 4);
    stream.emit("assistant-output-increment", { text: "More." }, 9);

    expect(await screen.findByText(/More\./)).toBeInTheDocument();
    expect(screen.getAllByText(/Looking\./)).toHaveLength(1);
    expect(connections).toBe(2);
  });

  it("does not repeat a call that still runs when the connection is retried", async () => {
    const stream = eventStream();
    let connections = 0;
    start(network({ old: () => json(UNDER_WAY) }, { events: () => (++connections === 1 ? json({}, 502) : stream.answer()) }));
    await open("Alpha");
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    stream.emit("tool-call-started", { call_id: "c1", tool_name: "grep", input: { pattern: "x" } }, 6);
    stream.emit("tool-call-completed", { call_id: "c1", outcome: "success", outputs: [{ kind: "text", text: "a.py:1: x" }] }, 7);

    await waitFor(() => expect(screen.getAllByTestId("tool-card")[0]).toHaveAttribute("data-state", "success"));
    expect(screen.getAllByTestId("tool-card")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it.each([
    ["answers 500", () => json({}, 500)],
    ["does not answer", () => Promise.reject<Response>(new TypeError("Failed to fetch"))],
  ])("says the connection is lost when the stream ends under its run and the second read %s", async (_how, second) => {
    const stream = eventStream();
    let reads = 0;
    start(network({ old: () => (++reads === 1 ? json(UNDER_WAY) : second()) }, { events: stream.answer }));
    await open("Alpha");
    await screen.findByText("Looking.");
    stream.emit("approval-requested", { request_id: "r1", tool_name: "grep", call_id: "c1", input_summary: "x" }, 6);
    await screen.findByRole("button", { name: "Allow" });
    stream.close();

    expect(await screen.findByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    // What waits for the person is still there to answer.
    expect(screen.getByRole("button", { name: "Allow" })).toBeInTheDocument();
    expect(reads).toBe(2);
  });

  it("offers to connect again, and does not ask on by itself, when the run goes on without its stream", async () => {
    const stream = eventStream();
    const net = network({ old: () => json(UNDER_WAY) }, { events: stream.answer });
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    stream.close();

    expect(await screen.findByRole("button", { name: "Retry" })).toBeInTheDocument();
    await flush();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
    expect(net.calls.filter((call) => call.endsWith("/events"))).toHaveLength(1);
  });

  it("reads it once more although the stream first held the end of an earlier run", async () => {
    const stream = eventStream();
    let closed = false;
    start(network({ old: () => json({ ...SECOND_UNDER_WAY, open: !closed, running: !closed }) }, { events: stream.answer }));
    await open("Alpha");
    await screen.findByText("Looking.");
    stream.emit("run-terminated", { reason: "natural-completion", turns_taken: 1 }, -10);
    await flush();
    closed = true;
    stream.close();

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
  });

  it("reads it once more when the stream of a retried connection ends under its run", async () => {
    const stream = eventStream();
    let connections = 0;
    let closed = false;
    const net = network(
      { old: () => json({ ...UNDER_WAY, open: !closed, running: !closed }) },
      { events: () => (++connections === 1 ? json({}, 502) : stream.answer()) },
    );
    start(net);
    await open("Alpha");
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(connections).toBe(2));
    closed = true;
    stream.close();

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
  });

  it("ends as an earlier one when it was closed before the connection is retried", async () => {
    let connections = 0;
    const net = network(
      { old: () => json({ ...UNDER_WAY, open: connections < 2, running: connections < 2 }) },
      { events: () => json({}, ++connections === 1 ? 502 : 404) },
    );
    start(net);
    await open("Alpha");
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    await flush();
    expect(connections).toBe(2);
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
  });

  it("does not ask again when the stream ends after its last run had ended well", async () => {
    const stream = eventStream();
    const net = network({ old: () => json(OPEN_IDLE) }, { events: stream.answer });
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    stream.close();
    await flush();
    await flush();

    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
    expect(composer()).toBeEnabled();
  });

  it("does not take a message that was refused for a run when the person retries", async () => {
    const net = network({ old: () => json(OPEN_IDLE) }, { events: eventStream().answer });
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith("/submit") ? Promise.resolve(json({}, 500)) : net.fetch(input, init)) as typeof globalThis.fetch;
    start({ fetch });
    await open("Alpha");
    await screen.findByText("Looking.");
    fireEvent.change(composer()!, { target: { value: "go on" } });
    fireEvent.submit(composer()!.closest("form")!);
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(composer()).toBeEnabled();
  });

  it("keeps the time of a message whose files went back to the composer", async () => {
    const net = network({ old: () => json(OPEN_IDLE) }, { events: eventStream().answer });
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/submit")) return Promise.resolve(json({}, 500));
      if (String(input).startsWith("/v1/uploads")) return Promise.resolve(json({ reference: "ref-1", name: "a.png" }));
      return net.fetch(input, init);
    }) as typeof globalThis.fetch;
    start({ fetch });
    await open("Alpha");
    await screen.findByText("Looking.");
    const file = new File(["x"], "a.png", { type: "image/png" });
    fireEvent.change(document.querySelector<HTMLInputElement>('input[type="file"]')!, { target: { files: [file] } });
    await waitFor(() => expect(document.querySelector(".attachment-name")).toHaveTextContent("a.png"));
    await flush();
    fireEvent.change(composer()!, { target: { value: "see this" } });
    fireEvent.submit(composer()!.closest("form")!);
    await screen.findByRole("button", { name: "Retry" });

    expect(transcript()).toHaveTextContent("see this");
    expect(transcript().querySelectorAll("time")).toHaveLength(2);
  });

  it("takes no message while the connection is lost under its run, and goes on after Retry", async () => {
    const stream = eventStream();
    let connections = 0;
    let closed = false;
    const net = network(
      { old: () => json({ ...UNDER_WAY, open: !closed, running: !closed }) },
      { events: () => (++connections === 1 ? json({}, 502) : stream.answer()) },
    );
    start(net);
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "go on" } });
    await open("Alpha");
    await screen.findByRole("button", { name: "Retry" });
    expect(composer()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    for (const each of screen.getAllByRole("button", { name: "Regenerate" })) expect(each).toBeDisabled();
    fireEvent.submit(composer()!.closest("form")!);
    await flush();
    expect(composer()).toHaveValue("go on");
    expect(net.calls).not.toContain("POST /v1/sessions/old/submit");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "Stop" })).toBeInTheDocument();
    stream.emit("tool-call-started", { call_id: "c1", tool_name: "grep", input: { pattern: "x" } }, 6);
    stream.emit("tool-call-completed", { call_id: "c1", outcome: "success", outputs: [{ kind: "text", text: "a.py:1: x" }] }, 7);
    await waitFor(() => expect(screen.getAllByTestId("tool-card")[0]).toHaveAttribute("data-state", "success"));
    expect(screen.getAllByTestId("tool-card")).toHaveLength(1);

    closed = true;
    stream.close();
    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    await flush();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
  });

  it("does not let an earlier run end the one this tab started, though its clock is behind", async () => {
    const stream = eventStream();
    const net = network({ old: () => json(OPEN_IDLE) }, { events: stream.answer });
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.parse(at(6)) - 10 * 60_000);
    try {
      say("go on");
      await waitFor(() => expect(net.calls).toContain("POST /v1/sessions/old/submit"));
      stream.emit("run-terminated", { reason: "natural-completion", turns_taken: 1 }, 6);
      await flush();
      await flush();

      expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    } finally {
      clock.mockRestore();
    }
  });

  it("goes on following it when the second read finds its run over, and asks no third time", async () => {
    const streams = [eventStream(), eventStream()];
    let connections = 0;
    let over = false;
    const net = network({ old: () => json(over ? OPEN_IDLE : UNDER_WAY) }, { events: () => streams[connections++]!.answer() });
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    over = true;
    streams[0]!.close();
    await waitFor(() => expect(connections).toBe(2));
    streams[1]!.emit("assistant-output-increment", { text: "Said by the other tab. " }, 9);
    expect(await screen.findByText(/Said by the other tab/)).toBeInTheDocument();
    streams[1]!.close();
    await flush();
    await flush();

    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
    expect(connections).toBe(2);
  });

  it("is an earlier one when it was closed right after the second read, without a third", async () => {
    const stream = eventStream();
    let connections = 0;
    let over = false;
    const net = network(
      { old: () => json(over ? OPEN_IDLE : UNDER_WAY) },
      { events: () => (++connections === 1 ? stream.answer() : json({}, 404)) },
    );
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    over = true;
    stream.close();

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    await flush();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
    expect(connections).toBe(2);
  });

  it("says Stopped, and asks no more, when its stream ends before Stop is answered", async () => {
    const stream = eventStream();
    const cancel = later();
    const net = network({ old: () => json(UNDER_WAY) }, { events: stream.answer });
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
      const answer = net.fetch(input, init);
      return String(input).endsWith("/cancel") ? cancel.promise : answer;
    }) as typeof globalThis.fetch;
    start({ fetch });
    await open("Alpha");
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await waitFor(() => expect(net.calls).toContain("POST /v1/sessions/old/cancel"));
    stream.close();
    await flush();
    await flush();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
    cancel.resolve(json({ resolved: true }));

    expect((await screen.findAllByText(/Stopped/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Disconnected/)).toBeNull();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
  });

  it("leaves the end of a run this tab started to the answer of its message", async () => {
    const stream = eventStream();
    const submit = later();
    const net = network({ old: () => json(OPEN_IDLE) }, { events: stream.answer });
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
      const answer = net.fetch(input, init);
      return String(input).endsWith("/submit") ? submit.promise : answer;
    }) as typeof globalThis.fetch;
    start({ fetch });
    await open("Alpha");
    await screen.findByText("Looking.");
    say("go on");
    await waitFor(() => expect(net.calls).toContain("POST /v1/sessions/old/submit"));
    stream.close();
    await flush();
    await flush();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    submit.resolve(json({ termination_reason: "natural-completion", turns_taken: 1 }));

    await waitFor(() => expect(composer()).toBeEnabled());
    expect(transcript()).toHaveTextContent("go on");
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
  });

  it("still asks for an approval that was requested before the read", async () => {
    const stream = eventStream();
    start(network({ old: () => json(UNDER_WAY) }, { events: stream.answer }));
    await open("Alpha");
    await screen.findByText("Looking.");
    stream.emit("approval-requested", { request_id: "r1", tool_name: "grep", call_id: "c1", input_summary: "x" }, 5);

    expect(await screen.findByRole("button", { name: "Allow" })).toBeInTheDocument();
  });

  it("is an earlier one when it was closed in between, without asking for it again", async () => {
    const net = network({ old: () => json(UNDER_WAY) });
    start(net);
    await open("Alpha");

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    expect(transcript()).toHaveTextContent("Not over yet: this run was still going when this was read.");
    expect(composer()).toBeEnabled();
    expect(screen.queryByText("This conversation has ended and cannot take new messages.")).toBeNull();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
  });

  it("reads it once more when the server closes it under its run", async () => {
    const stream = eventStream();
    let closed = false;
    const net = network({ old: () => json({ ...UNDER_WAY, open: !closed, running: !closed }) }, { events: stream.answer });
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    closed = true;
    stream.close();

    expect(await screen.findByText(GOES_ON)).toBeInTheDocument();
    expect(net.calls.filter((call) => call.endsWith("/messages"))).toHaveLength(2);
  });

  it("takes a message after a run that was cut off", async () => {
    start(network({ old: () => json({ ...UNDER_WAY, running: false }) }, { events: eventStream().answer }));
    await open("Alpha");

    expect(await screen.findByText("Did not finish: this run was cut off, so the reply above is not complete.")).toBeInTheDocument();
    expect(composer()).toBeEnabled();
    expect(screen.queryByText(GOES_ON)).toBeNull();
  });

  it("puts what is said next under its time, after what was read", async () => {
    const stream = eventStream();
    const net = network({ old: () => json(OPEN_IDLE) }, { events: stream.answer });
    start(net);
    await open("Alpha");
    await screen.findByText("Looking.");
    fireEvent.change(composer()!, { target: { value: "go on" } });
    fireEvent.submit(composer()!.closest("form")!);

    await waitFor(() => expect(net.calls).toContain("POST /v1/sessions/old/submit"));
    expect(transcript().querySelectorAll("time")).toHaveLength(2);
    expect(transcript().lastElementChild).toHaveTextContent("go on");
  });
});

it("waits for this tab's own release before it reads the conversation it just left", async () => {
  const cancel = later();
  const net = network({ new: () => json(EMPTY) }, { events: eventStream().answer });
  const fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
    const answer = net.fetch(input, init);
    return String(input) === "/v1/sessions/new/cancel" ? cancel.promise : answer;
  }) as typeof globalThis.fetch;
  CONVERSATIONS.push(["new", "Gamma"]);
  try {
    start({ fetch });
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "hello" } });
    fireEvent.submit(composer()!.closest("form")!);
    await waitFor(() => expect(net.calls).toContain("POST /v1/sessions/new/submit"));
    fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]!);
    await open("Gamma");
    await flush();
    expect(net.calls).not.toContain("GET /v1/sessions/new/messages");

    cancel.resolve(json({ resolved: true }));
    expect(await screen.findByText("Nothing was said in this conversation")).toBeInTheDocument();
  } finally {
    CONVERSATIONS.pop();
  }
});
