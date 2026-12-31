// Writing on in a conversation the server does not hold open (ADR 0029 D2/D4/D7, #48), through the
// real client, host and App over a stubbed network that answers when the test says so.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { oldConversation } from "../../../../packages/cowork-presentation/src/__fixtures__/oldConversation";
import { ApiClient } from "../api/client";
import type { AgentControlProjection, SessionMessagesView } from "../api/types";
import { App } from "../App";
import { ToastProvider } from "../components/Toast";
import { I18nProvider } from "../i18n/i18n";

const LINE = "Your message goes on in this conversation. The cost starts from zero.";
const GO_ON = "Write to go on in this conversation…";
const OPENING = "Opening this conversation. This can take a few seconds…";
const CONFLICT = "Another conversation of yours is still running, so your message was not sent.";
const ENDING = "The earlier run is still ending, so your message was not sent. It is still in the box: send it again in a few seconds.";
const BUSY = "The server is busy with another conversation. Try again later.";
const ENDED = "This conversation has ended and cannot take new messages.";

const READ = oldConversation("en", new Date(2026, 11, 18)) as SessionMessagesView;
const EMPTY: SessionMessagesView = { open: false, running: false, stored: true, items: [] };
const SONNET = "claude-sonnet-5-5";
const OPUS = "claude-opus-5-5";

const CONTROLS: AgentControlProjection = {
  session_id: "old",
  permission: {
    default_mode: null, selectable_modes: [], selection_scope: "run", rules_configured: false, rule_default: "ask",
    rule_decisions: ["deny", "ask", "allow"], plan_entry_available: false, plan_exit_requires_approval: true,
    active_run: null, last_accepted_run: null,
  },
  budget: { tracking: "available", pricing: "priced", message_guard: "enabled", session_guard: "within", monthly_guard: "near", pre_turn_guard: "enabled" },
  actions: [],
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const refusal = (detail: string, status = 409) => json({ detail }, status);
const opened = (model: string | null = SONNET, id = "old") => json({ session_id: id, model });

/** An answer the test gives by hand. */
function later() {
  let resolve!: (response: Response) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<Response>((done, failed) => {
    resolve = done;
    reject = failed;
  });
  return { promise, resolve, reject };
}
type Later = ReturnType<typeof later>;
type Answer = Response | Promise<Response>;

interface Options {
  messages?: Record<string, () => Answer>;
  /** What each `/open` answers, in order; the last one again after that. */
  open?: Array<() => Answer>;
  cancel?: (id: string) => Answer;
  submit?: () => Answer;
  newSession?: () => Answer;
  cost?: () => Answer;
  remove?: () => Answer;
  model?: string | null;
  /** The event stream that answers 404, counted from 1. */
  goneStream?: number;
}

function server({ messages = { old: () => json(READ) }, open = [() => opened()], cancel, submit, newSession, cost, remove, model = SONNET, goneStream }: Options = {}) {
  /** The calls that open, follow, send to or end a conversation, in order. */
  const calls: string[] = [];
  const all: string[] = [];
  const prompts: unknown[] = [];
  const submits: Later[] = [];
  const streams: Array<{ id: string; emit: (type: string, payload: unknown) => void; close: () => void }> = [];
  let openings = 0;
  let followed = 0;
  const fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    all.push(`${method} ${path}`);
    const [, id, what] = /^\/v1\/sessions\/([^/?]+)\/(\w+)/.exec(path) ?? [];
    if (id && what && ["open", "events", "submit", "cancel"].includes(what)) calls.push(`${what} ${id}`);
    if (path.endsWith("/agent-controls")) return json(CONTROLS);
    if (what === "messages") return messages[id!]?.() ?? json({}, 404);
    if (what === "open") return open[Math.min(openings++, open.length - 1)]!();
    if (what === "cancel") return cancel?.(id!) ?? json({ resolved: true });
    if (what === "cost") return cost?.() ?? json({ session_id: id, usd_spent: "0.500" });
    if (what === "submit") {
      prompts.push(JSON.parse(String(init?.body)));
      if (submit) return submit();
      submits.push(later());
      return submits[submits.length - 1]!.promise;
    }
    if (what === "events") {
      if (++followed === goneStream) return json({}, 404);
      let controller!: ReadableStreamDefaultController<Uint8Array>;
      const body = new ReadableStream<Uint8Array>({ start: (each) => void (controller = each) });
      streams.push({
        id: id!,
        emit: (type, payload) => controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ type, payload, occurred_at: new Date().toISOString() })}\n\n`)),
        close: () => controller.close(),
      });
      return new Response(body, { status: 200 });
    }
    if (method === "GET" && path === "/v1/sessions") {
      return json(
        [["other", "Beta", "2026-12-20T00:00:00Z"], ["old", "Alpha", "2026-12-18T00:00:00Z"]].map(([session_id, label, at]) => ({
          session_id, label, last_active_at: at, created_at: at, starred: false, model,
        })),
      );
    }
    if (method === "POST" && path === "/v1/sessions") return newSession?.() ?? json({ session_id: "new" });
    if (path === "/v1/models") return json([{ id: SONNET, label: SONNET }, { id: OPUS, label: OPUS }]);
    if (path.startsWith("/v1/uploads")) return json({ reference: "ref-1", name: "a.png" });
    if (method === "DELETE") return remove?.() ?? json({ resolved: true });
    if (method === "PATCH") return json({ resolved: true });
    return json({}, 404);
  }) as typeof globalThis.fetch;
  return { fetch, calls, all, prompts, submits, streams };
}

const onUnauthorized = vi.fn();
function start(net: { fetch: typeof fetch }) {
  return render(
    <I18nProvider>
      <ToastProvider>
        <App client={new ApiClient({ fetch: net.fetch })} onUnauthorized={onUnauthorized} />
      </ToastProvider>
    </I18nProvider>,
  );
}
const flush = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));
const panel = () => within(document.querySelector<HTMLElement>(".conversation-panel")!);
const select = async (label: string) => fireEvent.click(await panel().findByText(label));
const box = () => screen.queryByLabelText<HTMLTextAreaElement>("prompt");
const say = (text: string) => {
  fireEvent.change(box()!, { target: { value: text } });
  fireEvent.submit(box()!.closest("form")!);
};
const transcript = () => screen.getByTestId("messages");
const divider = () => transcript().querySelector(".message-reopened");
const header = () => within(document.querySelector<HTMLElement>(".chat-header")!);
const column = () => document.querySelector<HTMLElement>(".activity-column")!;
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const newConversation = () => fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]!);

/** Alpha is read and its composer is there. */
async function read(net: ReturnType<typeof server>) {
  const view = start(net);
  await select("Alpha");
  await screen.findByText(LINE);
  return view;
}
/** Alpha is read, and `text` was sent and is on its way. */
async function sending(net: ReturnType<typeof server>, text = "go on") {
  const view = await read(net);
  say(text);
  await waitFor(() => expect(net.calls).toContain("open old"));
  return view;
}
/** A conversation this tab opened, stopped by the person during its first reply. */
async function stopped(net: ReturnType<typeof server>) {
  const view = start(net);
  fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "first" } });
  fireEvent.submit(box()!.closest("form")!);
  await waitFor(() => expect(net.calls).toContain("submit new"));
  net.streams[0]!.emit("assistant-output-increment", { text: "Half a reply" });
  await screen.findByText("Half a reply");
  press("Stop");
  await within(column()).findAllByText("Stopped by you");
  return view;
}
/** A conversation this tab opened, whose first run failed: its ending card offers Retry. */
async function failed(net: ReturnType<typeof server>) {
  const view = start(net);
  fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "first" } });
  fireEvent.submit(box()!.closest("form")!);
  await waitFor(() => expect(retry()).toBeEnabled());
  return view;
}
const FAILED = () => json({ termination_reason: "unrecoverable-error", turns_taken: 1 });
const retry = () => within(column()).getByRole("button", { name: "Retry" });
async function remove(label: string) {
  const row = within((await panel().findByText(label)).closest("li")!);
  fireEvent.click(row.getByRole("button", { name: "Conversation menu" }));
  fireEvent.click(row.getByRole("button", { name: "Delete" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
}
/** What a refusal leaves: the page as before the send, and the message once, in the box. */
function expectGivenBack(text: string) {
  expect(box()).toHaveValue(text);
  expect(transcript()).not.toHaveTextContent(text);
  expect(divider()).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  expect(screen.getByText("Tools used in this conversation")).toBeInTheDocument();
  expect(header().getByRole("status")).toBeEmptyDOMElement();
}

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

describe("an earlier conversation whose last run failed (#81)", () => {
  it("is opened again by Retry on its last line, which sends the last message", async () => {
    const said = READ.items.slice(0, -1);
    const net = server({
      messages: { old: () => json({ ...READ, items: [
        ...said,
        { position: 90, recorded_at: "2026-12-18T09:30:00Z", role: "user", blocks: [{ kind: "text", text: "try this" }] },
        { position: 91, recorded_at: "2026-12-18T09:30:01Z", ended: "unrecoverable-error", turns_taken: 0 },
      ] }) },
    });
    await read(net);

    fireEvent.click(within(transcript()).getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(net.calls).toContain("submit old"));
    expect(net.calls).toContain("open old");
    expect(JSON.stringify(net.prompts)).toContain("try this");
    expect(within(transcript()).queryByRole("button", { name: "Retry" })).toBeNull();
  });
});

describe("an earlier conversation that was read", () => {
  it("can be written in, and says before one writes that it goes on there and what it costs", async () => {
    const net = server();
    start(net);
    const chosen = await panel().findByText("Alpha");
    chosen.closest("button")!.focus();
    fireEvent.click(chosen);
    await screen.findByText(LINE);

    expect(box()).toBeEnabled();
    expect(box()).toHaveAttribute("placeholder", GO_ON);
    // The person is in the list, not in the box.
    expect(box()).not.toHaveFocus();
    expect(screen.queryByRole("button", { name: "Start a new chat" })).toBeNull();
    // Drawn as an earlier one all the same.
    expect(header().getByRole("status")).toBeEmptyDOMElement();
    expect(screen.getByText("Tools used in this conversation")).toBeInTheDocument();
    expect(within(transcript()).queryByRole("button", { name: "Regenerate" })).toBeNull();
    fireEvent.change(box()!, { target: { value: "half typed" } });
    expect(screen.getByText(LINE)).toBeInTheDocument();
    expect(net.calls).toEqual([]);
  });

  it("shows no cost, which would count from a reopening nobody sees here, also not in the settings", async () => {
    const net = server();
    await read(net);
    press("Settings");
    fireEvent.click(screen.getByRole("tab", { name: "Agent controls" }));
    expect(await screen.findByRole("region", { name: "Cost and budget" })).toHaveTextContent("Conversation spend");
    await flush();

    expect(net.all).not.toContain("GET /v1/sessions/old/cost");
    expect(net.all).toContain("GET /v1/cost/monthly");
    expect(document.body).not.toHaveTextContent("0.500");
  });

  it("shows no cost that was asked for while it was still open", async () => {
    const cost = later();
    const net = server({ messages: { old: () => json({ ...READ, open: true }) }, cost: () => cost.promise, goneStream: 1 });
    await read(net);
    expect(net.all.filter((call) => call.endsWith("/cost"))).not.toHaveLength(0);
    cost.resolve(json({ session_id: "old", usd_spent: "0.500" }));
    await flush();
    await flush();

    expect(document.body).not.toHaveTextContent("0.500");
  });

  it("can be written in when nothing was said in it", async () => {
    const net = server({ messages: { old: () => json(EMPTY) }, open: [() => later().promise] });
    start(net);
    await select("Alpha");
    await screen.findByText("Nothing was said in this conversation");
    say("the first word");

    expect(transcript()).toHaveTextContent("the first word");
    expect(divider()).toHaveTextContent(OPENING);
  });

  it("leads to a new chat where the server keeps no conversations", async () => {
    start(server({ messages: { old: () => json({ ...EMPTY, stored: false }) } }));
    await select("Alpha");

    expect(await screen.findByText("To go on, start a new chat.")).toBeInTheDocument();
    expect(box()).toBeNull();
  });
});

describe("a message into a conversation that is not open", () => {
  it("is there at once, under the word that the conversation is being opened, and the rest stays as it was", async () => {
    const net = server({ open: [() => later().promise] });
    await sending(net);

    expect(transcript().lastElementChild).toHaveTextContent(`${OPENING}go on`);
    expect(box()).toBeDisabled();
    expect(box()).toHaveValue("");
    expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled();
    expect(header().getByRole("status")).toBeEmptyDOMElement();
    expect(screen.getByText("Tools used in this conversation")).toBeInTheDocument();
    expect(panel().getAllByText(/Alpha|Beta/).map((each) => each.textContent)).toEqual(["Beta", "Alpha"]);
    expect(net.calls).toEqual(["open old"]);
  });

  it("goes on there once it is open: followed, sent, live, on top of the list", async () => {
    const answer = later();
    const net = server({ open: [() => answer.promise] });
    await sending(net);
    answer.resolve(opened());
    await waitFor(() => expect(net.calls).toEqual(["open old", "events old", "submit old"]));

    expect(net.prompts).toEqual([{ prompt: "go on" }]);
    expect(divider()).toHaveTextContent(/^Opened again · \w{3} \d+ \d\d:\d\d · claude-sonnet-5-5$/);
    expect(within(transcript()).getAllByText("go on")).toHaveLength(1);
    expect(header().getByRole("status")).toHaveTextContent("Running");
    expect(screen.queryByText("Tools used in this conversation")).toBeNull();
    expect(screen.queryByText(LINE)).toBeNull();
    expect(box()).toHaveAttribute("placeholder", GO_ON);
    expect(panel().getAllByText(/^(Alpha|Beta)$/).map((each) => each.textContent)).toEqual(["Alpha", "Beta"]);
    // It keeps its name.
    expect(net.all.filter((call) => call.startsWith("PATCH"))).toEqual([]);

    net.streams[0]!.emit("assistant-output-increment", { text: "Here we go." });
    expect(await screen.findByText("Here we go.")).toBeInTheDocument();
    expect(transcript()).toHaveTextContent("The lockfile is updated and the build passes.");

    // This tab holds it now.
    newConversation();
    await waitFor(() => expect(net.calls).toContain("cancel old"));
  });

  it("counts the cost from the reopening, and says so in the header, the foot and the settings", async () => {
    const cost = later();
    const net = server({ cost: () => cost.promise.then((answer) => answer.clone()) });
    await sending(net);
    await waitFor(() => expect(net.calls).toContain("submit old"));
    expect(document.body).not.toHaveTextContent("0.500");
    cost.resolve(json({ session_id: "old", usd_spent: "0.006" }));

    expect(await header().findByText("Since opened again $0.006")).toBeInTheDocument();
    // The foot says it folded, too: the header may have no room for the figure.
    expect(document.querySelector(".inspection-foot-cost")).toHaveTextContent("Cost since opened again $0.006");
    press("Inspect");
    expect(screen.getByText("Cost since opened again").nextSibling).toHaveTextContent("$0.006");
    expect(screen.queryByText("Cost this conversation")).toBeNull();
    press("Settings");
    fireEvent.click(screen.getByRole("tab", { name: "Agent controls" }));
    const settings = within(await screen.findByRole("region", { name: "Cost and budget" }));
    expect(settings.getByText("Cost since opened again").nextSibling).toHaveTextContent("$0.006");
  });

  it("says which model answers now, and from where on, when it is another one", async () => {
    const net = server({ open: [() => opened(OPUS)] });
    await sending(net);
    await waitFor(() => expect(net.calls).toContain("submit old"));

    expect(divider()).toHaveTextContent(/Now with claude-opus-5-5, before claude-sonnet-5-5$/);
    expect(divider()).toHaveAttribute("data-changed");
    expect(document.querySelector(".composer-surface .active-model")).toHaveTextContent(OPUS);
    expect(column()).toHaveTextContent(OPUS);
    expect(column()).not.toHaveTextContent(SONNET);
  });

  it("does not go on showing the old model when the server's own default answers", async () => {
    const net = server({ open: [() => opened(null)] });
    await sending(net);
    await waitFor(() => expect(net.calls).toContain("submit old"));

    expect(divider()).toHaveTextContent(/Now with Default model, before claude-sonnet-5-5$/);
    expect(document.querySelector(".composer-surface .active-model")).toBeNull();
    expect(column()).not.toHaveTextContent(SONNET);
  });

  it.each([
    [null, /^Opened again · \w{3} \d+ \d\d:\d\d$/],
    [OPUS, /^Opened again · \w{3} \d+ \d\d:\d\d · claude-opus-5-5$/],
  ])("compares nothing when the model before is not known (now: %s)", async (model, words) => {
    const net = server({ model: null, open: [() => opened(model)] });
    await sending(net);
    await waitFor(() => expect(net.calls).toContain("submit old"));

    expect(divider()).toHaveTextContent(words);
    expect(divider()).not.toHaveAttribute("data-changed");
  });

  it("takes its files along, and brings them back when it is refused", async () => {
    const net = server({ open: [() => refusal("the conversation is still ending"), () => opened()] });
    await read(net);
    const file = new File(["x"], "a.png", { type: "image/png" });
    fireEvent.change(document.querySelector<HTMLInputElement>('input[type="file"]')!, { target: { files: [file] } });
    await waitFor(() => expect(document.querySelector(".attachment-name")).toHaveTextContent("a.png"));
    await flush();
    say("see this");
    expect(within(transcript()).getAllByText("a.png").length).toBeGreaterThan(0);
    expect(document.querySelector(".attachment-name")).toBeNull();

    await screen.findByText(ENDING);
    expect(document.querySelectorAll(".attachment-name")).toHaveLength(1);

    fireEvent.submit(box()!.closest("form")!);
    await waitFor(() => expect(net.prompts).toEqual([{ prompt: "see this", uploads: [{ reference: "ref-1" }] }]));
  });
});

describe("a conversation the server does not open", () => {
  it("offers to end the other conversation only when one runs, and then sends into this one", async () => {
    const net = server({
      open: [() => refusal("a run is already active"), () => opened()],
      cancel: (id) => (id === "other" ? json({ resolved: true }) : json({}, 404)),
    });
    await sending(net);

    expect(await screen.findByText(CONFLICT)).toBeInTheDocument();
    expectGivenBack("go on");
    expect(box()).toHaveFocus();
    expect(screen.getByText(LINE)).toBeInTheDocument();
    press("End it and send");
    await waitFor(() => expect(net.calls).toEqual(["open old", "cancel other", "open old", "events old", "submit old"]));
    expect(screen.queryByText(CONFLICT)).toBeNull();
    expect(within(transcript()).getAllByText("go on")).toHaveLength(1);
  });

  it("does not offer that a second time, and never ends the conversation it is for", async () => {
    const net = server({ open: [() => refusal("a run is already active")] });
    await sending(net);
    await screen.findByText(CONFLICT);
    press("End it and send");

    expect(await screen.findByText(BUSY)).toBeInTheDocument();
    expectGivenBack("go on");
    expect(screen.queryByRole("button", { name: "End it and send" })).toBeNull();
    expect(net.calls).toEqual(["open old", "cancel other", "open old"]);
  });

  it("leaves the text in the box when the person went elsewhere while the other conversation was ended", async () => {
    const cancel = later();
    const net = server({ messages: { old: () => json(READ), other: () => json(EMPTY) }, open: [() => refusal("a run is already active")], cancel: () => cancel.promise });
    await sending(net);
    await screen.findByText(CONFLICT);
    press("End it and send");
    await waitFor(() => expect(net.calls).toContain("cancel other"));
    await select("Beta");
    await screen.findByText("Nothing was said in this conversation");
    cancel.resolve(json({ resolved: true }));

    await waitFor(() => expect(box()).toHaveValue("go on"));
    expect(net.calls.filter((call) => call.startsWith("open"))).toEqual(["open old"]);
  });

  it("keeps what was typed while the other conversation was being ended", async () => {
    const cancel = later();
    const net = server({ open: [() => refusal("a run is already active")], cancel: () => cancel.promise });
    await sending(net);
    await screen.findByText(CONFLICT);
    press("End it and send");
    await waitFor(() => expect(net.calls).toContain("cancel other"));
    fireEvent.change(box()!, { target: { value: "and this" } });
    cancel.resolve(json({}, 404));

    await screen.findByText(BUSY);
    expect(box()).toHaveValue("go on\n\nand this");
  });

  it.each([
    ["its earlier run still ends", () => refusal("the conversation is still ending"), ENDING],
    ["there is no place", () => refusal("capacity exceeded", 429), BUSY],
    ["a 409 of another kind", () => refusal("something new"), BUSY],
  ])("says why, without a button, when %s", async (_why, answer, words) => {
    await sending(server({ open: [answer] }), "line one\nline two");

    expect(await screen.findByRole("alert")).toHaveTextContent(words);
    expect(within(screen.getByRole("alert")).queryByRole("button")).toBeNull();
    expectGivenBack("line one\nline two");
    expect(box()).toBeEnabled();
    expect(box()).toHaveFocus();
  });

  it("offers a new chat with the text when it is gone", async () => {
    const net = server({ open: [() => json({ detail: "not found" }, 404)] });
    await sending(net);

    expect(await screen.findByText(ENDED)).toBeInTheDocument();
    expectGivenBack("go on");
    expect(box()).toBeDisabled();
    expect(screen.queryByText(LINE)).toBeNull();
    expect(net.all.filter((call) => call === "GET /v1/sessions")).toHaveLength(2);
    press("Start a new chat");
    expect(box()).toHaveValue("go on");
    expect(box()).toBeEnabled();
    fireEvent.submit(box()!.closest("form")!);
    await waitFor(() => expect(net.calls).toContain("submit new"));
  });

  it("asks for a login with the text when the token is refused", async () => {
    await sending(server({ open: [() => json({}, 401)] }));
    await waitFor(() => expect(onUnauthorized).toHaveBeenCalledWith("go on", []));
  });

  it("asks for a login with the text when another call finds the token refused meanwhile", async () => {
    await sending(server({ open: [() => later().promise], remove: () => json({}, 401) }));
    await remove("Beta");
    await waitFor(() => expect(onUnauthorized).toHaveBeenCalledWith("go on", []));
  });

  it.each([
    ["fails", (answer: Later) => answer.resolve(json({}, 500))],
    ["cannot be reached", (answer: Later) => answer.reject(new TypeError("Failed to fetch"))],
  ])("says the connection is lost when the server %s, and Retry only clears that", async (_how, settle) => {
    const answer = later();
    const net = server({ open: [() => answer.promise, () => opened()] });
    await sending(net);
    settle(answer);

    expect(await screen.findByRole("alert")).toHaveTextContent("Disconnected");
    expectGivenBack("go on");
    press("Retry");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(box()).toHaveValue("go on");
    expect(net.calls).toEqual(["open old"]);

    // It may be open on the server all the same: leaving releases it.
    newConversation();
    await waitFor(() => expect(net.calls).toEqual(["open old", "cancel old"]));
  });
});

describe("a message the server does not take, because the conversation closed meanwhile", () => {
  const OPEN: SessionMessagesView = { ...READ, open: true };

  it("opens it again with the same message, once", async () => {
    const answers = [() => json({}, 404), () => later().promise];
    const net = server({ messages: { old: () => json(OPEN) }, submit: () => answers.shift()!() });
    start(net);
    await select("Alpha");
    await screen.findByText("The lockfile is updated and the build passes.");
    say("go on");

    await waitFor(() => expect(net.calls).toEqual(["events old", "submit old", "open old", "events old", "submit old"]));
    expect(within(transcript()).getAllByText("go on")).toHaveLength(1);
    expect(divider()).toHaveTextContent(/^Opened again/);
    expect(screen.queryByText(ENDED)).toBeNull();
  });

  it("does not go round: a second one is the end of it", async () => {
    const net = server({ messages: { old: () => json(OPEN) }, submit: () => json({}, 404) });
    start(net);
    await select("Alpha");
    await screen.findByText("The lockfile is updated and the build passes.");
    say("go on");

    expect(await screen.findByText(ENDED)).toBeInTheDocument();
    await flush();
    expect(net.calls).toEqual(["events old", "submit old", "open old", "events old", "submit old"]);
    expect(box()).toHaveValue("go on");
    expect(transcript()).not.toHaveTextContent("go on");
  });

  it("ends there, too, when the new stream finds it gone before the message does", async () => {
    const net = server({ messages: {}, goneStream: 2 });
    await stopped(net);
    say("second");
    await waitFor(() => expect(net.submits).toHaveLength(2));
    await flush();
    net.submits[1]!.resolve(json({}, 404));

    expect(await screen.findByText(ENDED)).toBeInTheDocument();
    expect(box()).toHaveValue("second");
    expect(transcript()).not.toHaveTextContent("second");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("is a closed one from then on, also when the person does not wait for the opening", async () => {
    const answer = later();
    const answers = [() => json({}, 404), () => later().promise];
    const net = server({ messages: { old: () => json(OPEN) }, open: [() => answer.promise, () => opened()], submit: () => answers.shift()!() });
    start(net);
    await select("Alpha");
    await screen.findByText("The lockfile is updated and the build passes.");
    say("go on");
    await waitFor(() => expect(net.calls).toContain("open old"));
    press("Stop");

    expect(screen.getByText(LINE)).toBeInTheDocument();
    expect(box()).toHaveValue("go on");
    // The next message waits for what this opening opened to be released.
    fireEvent.submit(box()!.closest("form")!);
    await flush();
    expect(net.calls).toEqual(["events old", "submit old", "open old"]);
    answer.resolve(opened());
    await waitFor(() => expect(net.calls).toEqual(["events old", "submit old", "open old", "cancel old", "open old", "events old", "submit old"]));
  });

  it("is not lost to Retry on the card of the failed run before it", async () => {
    const answer = later();
    const answers = [FAILED, () => json({}, 404), () => later().promise];
    const net = server({ messages: {}, open: [() => answer.promise], submit: () => answers.shift()!() });
    await failed(net);
    say("second");
    await waitFor(() => expect(net.calls).toContain("open new"));
    fireEvent.click(retry());
    await flush();
    answer.resolve(opened(SONNET, "new"));

    await waitFor(() => expect(net.prompts).toEqual([{ prompt: "first" }, { prompt: "second" }, { prompt: "second" }]));
    expect(within(transcript()).getAllByText("second")).toHaveLength(1);
    expect(net.calls.filter((call) => call === "open new")).toHaveLength(1);
  });

  it("holds Retry on that card while it is being opened", async () => {
    const answers = [FAILED, () => json({}, 404)];
    const net = server({ messages: {}, open: [() => later().promise], submit: () => answers.shift()!() });
    await failed(net);
    say("second");
    await waitFor(() => expect(net.calls).toContain("open new"));

    expect(retry()).toBeDisabled();
    press("Stop");
    expect(retry()).toBeEnabled();
  });
});

describe("not waiting for the opening", () => {
  it("gives the message back at once on Stop, and releases what opens late", async () => {
    const answer = later();
    const net = server({ open: [() => answer.promise, () => opened()] });
    await sending(net);
    press("Stop");

    expectGivenBack("go on");
    expect(box()).toHaveFocus();
    expect(net.calls).toEqual(["open old"]);

    // Sent again before the server answered: that waits for the release.
    fireEvent.submit(box()!.closest("form")!);
    await flush();
    expect(net.calls).toEqual(["open old"]);
    answer.resolve(opened());
    await waitFor(() => expect(net.calls).toEqual(["open old", "cancel old", "open old", "events old", "submit old"]));
    expect(net.prompts).toEqual([{ prompt: "go on" }]);
  });

  it("has nothing to release when the server refused it", async () => {
    const answer = later();
    const net = server({ open: [() => answer.promise] });
    await sending(net);
    press("Stop");
    answer.resolve(refusal("a run is already active"));
    await flush();

    expect(net.calls).toEqual(["open old"]);
    expect(screen.queryByRole("alert")).toBeNull();
    expectGivenBack("go on");
  });

  it.each([
    ["starts a new chat", async () => newConversation()],
    ["selects another conversation", async () => void (await select("Beta"))],
    ["deletes it", async () => remove("Alpha")],
  ])("releases it, and changes nothing on the page, when the person %s meanwhile", async (_what, leave) => {
    const answer = later();
    const net = server({ messages: { old: () => json(READ), other: () => json(EMPTY) }, open: [() => answer.promise] });
    await sending(net);
    await leave();
    await waitFor(() => expect(document.querySelector(".conversation-view")).not.toHaveTextContent("lockfile"));
    answer.resolve(opened());

    await waitFor(() => expect(net.calls).toEqual(["open old", "cancel old"]));
    await flush();
    const shown = document.querySelector(".conversation-view")!;
    expect(shown.querySelector(".message-user, .message-reopened")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(box()).toHaveValue("go on");
  });

  it("lets a message elsewhere wait for that release", async () => {
    const answer = later();
    const net = server({ open: [() => answer.promise] });
    await sending(net);
    newConversation();
    say("something else");
    await flush();
    expect(net.all).not.toContain("POST /v1/sessions");
    answer.resolve(opened());

    await waitFor(() => expect(net.calls).toEqual(["open old", "cancel old", "events new", "submit new"]));
  });

  it("releases it when the person logs out meanwhile", async () => {
    const answer = later();
    const net = server({ open: [() => answer.promise] });
    const view = await sending(net);
    view.unmount();
    answer.resolve(opened());

    await waitFor(() => expect(net.calls).toEqual(["open old", "cancel old"]));
  });
});

describe("after Stop", () => {
  it("one can write on at once, in the same conversation", async () => {
    const net = server({ messages: {} });
    await stopped(net);

    expect(screen.queryByText(ENDED)).toBeNull();
    expect(box()).toBeEnabled();
    expect(box()).toHaveFocus();
    expect(box()).toHaveAttribute("placeholder", GO_ON);
    expect(screen.getByText(LINE)).toBeInTheDocument();
    expect(await header().findByText("$0.500")).toBeInTheDocument();
    expect(transcript()).toHaveTextContent("Half a reply");

    say("and now this");
    await waitFor(() => expect(net.calls).toEqual(["events new", "submit new", "cancel new", "open new", "events new", "submit new"]));
    expect(divider()).toHaveTextContent(/^Opened again/);
    expect(divider()!.nextElementSibling).toHaveTextContent("and now this");
    expect(transcript()).toHaveTextContent("Half a reply");
  });

  it("counts a Stop the server answers with 404 as stopped", async () => {
    const net = server({ messages: {}, cancel: () => json({}, 404) });
    await stopped(net);

    expect(screen.queryByText(/Disconnected/)).toBeNull();
    expect(box()).toBeEnabled();
  });

  it("does not let the answer to a second press touch what was sent since", async () => {
    const cancels = [later(), later()];
    const answers = [...cancels];
    const net = server({ messages: {}, cancel: () => answers.shift()!.promise });
    start(net);
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "first" } });
    fireEvent.submit(box()!.closest("form")!);
    await waitFor(() => expect(net.calls).toContain("submit new"));
    press("Stop");
    press("Stop");
    cancels[0]!.resolve(json({ resolved: true }));
    await within(column()).findAllByText("Stopped by you");
    say("second");
    await waitFor(() => expect(net.calls.filter((call) => call === "submit new")).toHaveLength(2));
    cancels[1]!.resolve(json({}, 404));
    await flush();

    expect(header().getByRole("status")).toHaveTextContent("Running");
    expect(screen.queryByText(LINE)).toBeNull();
    // It is still this tab's to release.
    newConversation();
    await waitFor(() => expect(net.calls.filter((call) => call === "cancel new")).toHaveLength(3));
  });

  it.each([
    ["with the run's end", (late: Later) => late.resolve(json({ termination_reason: "cancelled", turns_taken: 1 }))],
    ["with a failure", (late: Later) => late.resolve(json({}, 500))],
    ["with 404", (late: Later) => late.resolve(json({}, 404))],
    ["not at all", (late: Later) => late.reject(new TypeError("Failed to fetch"))],
  ])("the stopped run's late answer (%s) does not touch the new message", async (_how, settle) => {
    for (const when of ["opening", "running"]) {
      const answer = later();
      const net = server({ messages: {}, open: [() => answer.promise] });
      const view = await stopped(net);
      say("second");
      await waitFor(() => expect(net.calls).toContain("open new"));
      if (when === "running") {
        answer.resolve(opened(SONNET, "new"));
        await waitFor(() => expect(net.submits).toHaveLength(2));
      }
      settle(net.submits[0]!);
      await flush();

      expect(within(transcript()).getAllByText("second")).toHaveLength(1);
      expect(box()).toHaveValue("");
      expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
      expect(screen.queryByRole("alert")).toBeNull();
      if (when === "opening") answer.resolve(opened(SONNET, "new"));
      await waitFor(() => expect(net.submits).toHaveLength(2));
      expect(net.prompts[1]).toEqual({ prompt: "second" });
      expect(header().getByRole("status")).toHaveTextContent("Running");
      expect(screen.queryByText(LINE)).toBeNull();
      view.unmount();
    }
  });

  it("a late failure of the stopped run neither brings its text back nor reads as a lost connection", async () => {
    const net = server({ messages: {} });
    await stopped(net);
    fireEvent.change(box()!, { target: { value: "half typed" } });
    net.submits[0]!.resolve(json({}, 500));
    await flush();

    expect(box()).toHaveValue("half typed");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("follows the new run although the old stream has not ended, and its end changes nothing", async () => {
    const net = server({ messages: {} });
    await stopped(net);
    say("second");
    await waitFor(() => expect(net.submits).toHaveLength(2));
    net.streams[0]!.close();
    await flush();
    net.streams[1]!.emit("assistant-output-increment", { text: "The second reply" });

    expect(await screen.findByText("The second reply")).toBeInTheDocument();
    expect(header().getByRole("status")).toHaveTextContent("Running");
    // Stop still finds the new stream's conversation.
    press("Stop");
    await waitFor(() => expect(net.calls.filter((call) => call === "cancel new")).toHaveLength(2));
  });

  it.each(["opening", "running"])("is not replaced by a read from before the reopening (%s)", async (when) => {
    // Another tab's run: its stream ends, so the records are read once more, and that takes a while.
    const second = later();
    const answer = later();
    const running: SessionMessagesView = {
      open: true, running: true, stored: true,
      items: [{ position: 1, recorded_at: "2026-12-18T09:00:00Z", role: "user", blocks: [{ kind: "text", text: "look around" }] }],
    };
    let reads = 0;
    const net = server({ messages: { old: () => (++reads === 1 ? json(running) : second.promise) }, open: [() => answer.promise] });
    start(net);
    await select("Alpha");
    await screen.findByText("look around");
    net.streams[0]!.close();
    await waitFor(() => expect(reads).toBe(2));
    press("Stop");
    await waitFor(() => expect(box()).toBeEnabled());
    say("go on");
    await waitFor(() => expect(net.calls).toContain("open old"));
    if (when === "running") {
      answer.resolve(opened());
      await waitFor(() => expect(net.calls).toContain("submit old"));
    }
    second.resolve(json({ ...running, running: false }));
    await flush();
    if (when === "opening") {
      // It is not followed before the server has opened it.
      expect(net.calls).toEqual(["events old", "cancel old", "open old"]);
      answer.resolve(opened());
      await waitFor(() => expect(net.calls).toContain("submit old"));
    }

    expect(net.calls).toEqual(["events old", "cancel old", "open old", "events old", "submit old"]);
    expect(transcript()).toHaveTextContent("go on");
    expect(header().getByRole("status")).toHaveTextContent("Running");
  });

  it("runs the last message again from the reply", async () => {
    const net = server({ messages: {} });
    await stopped(net);
    fireEvent.click(within(transcript()).getByRole("button", { name: "Regenerate" }));
    await waitFor(() => expect(net.prompts).toEqual([{ prompt: "first" }, { prompt: "first" }]));
    expect(net.calls).toContain("open new");
  });

  it("runs the last message again from the card of a failed run, and leaves what is in the box", async () => {
    const answers = [FAILED, () => json({}, 404), () => later().promise];
    const net = server({
      messages: {},
      open: [() => refusal("the conversation is still ending"), () => opened(SONNET, "new")],
      submit: () => answers.shift()!(),
    });
    await failed(net);
    say("second");
    await screen.findByText(ENDING);
    fireEvent.click(retry());

    await waitFor(() => expect(net.prompts).toEqual([{ prompt: "first" }, { prompt: "second" }, { prompt: "first" }]));
    expect(divider()!.nextElementSibling).toHaveTextContent("first");
    expect(box()).toHaveValue("second");
  });

  it("drops the old cost until the new one is there, and says that the tokens count anew as well", async () => {
    const next = later();
    let cost = (): Answer => json({ session_id: "new", usd_spent: "0.500" });
    const usage = (input_tokens: number, output_tokens: number) => ({ usage: { input_tokens, output_tokens, cached_tokens: 0, reasoning_tokens: 0 } });
    const net = server({ messages: {}, cost: () => cost() });
    start(net);
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "first" } });
    fireEvent.submit(box()!.closest("form")!);
    await waitFor(() => expect(net.calls).toContain("submit new"));
    net.streams[0]!.emit("turn-completed", usage(120, 40));
    expect(await header().findByText("conversation 120 in / 40 out")).toBeInTheDocument();
    press("Stop");
    await within(column()).findAllByText("Stopped by you");
    expect(await header().findByText("$0.500")).toBeInTheDocument();
    expect(document.querySelector(".inspection-foot-cost")).toHaveTextContent("$0.500");

    cost = () => next.promise.then((answer) => answer.clone());
    say("second");
    await waitFor(() => expect(net.submits).toHaveLength(2));
    expect(document.body).not.toHaveTextContent("0.500");
    net.streams[1]!.emit("turn-completed", usage(10, 5));
    expect(await header().findByText("Since opened again 10 in / 5 out")).toBeInTheDocument();
    next.resolve(json({ session_id: "new", usd_spent: "0.006" }));
    expect(await header().findByText("Since opened again $0.006")).toBeInTheDocument();
    expect(document.querySelector(".inspection-foot-cost")).toHaveTextContent("Cost since opened again $0.006");
  });

  it.each([
    ["the files are fine", () => json({ actions: ["attach_non_image_upload"] })],
    ["the server has closed the conversation", () => json({}, 404)],
  ])("nothing is sent that was stopped while its files were checked, also when %s", async (_what, checked) => {
    const net = server();
    const controls = later();
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith("/agent-controls") && net.calls.includes("events old") ? controls.promise : net.fetch(input, init)) as typeof globalThis.fetch;
    start({ fetch });
    await select("Alpha");
    await screen.findByText(LINE);
    fireEvent.change(document.querySelector<HTMLInputElement>('input[type="file"]')!, { target: { files: [new File(["x"], "a.txt", { type: "text/plain" })] } });
    await waitFor(() => expect(document.querySelector(".attachment-name")).toBeInTheDocument());
    await flush();
    say("read it");
    await waitFor(() => expect(net.calls).toContain("events old"));
    press("Stop");
    await waitFor(() => expect(net.calls).toContain("cancel old"));
    controls.resolve(checked());
    await flush();

    expect(net.calls).toEqual(["open old", "events old", "cancel old"]);
    expect(box()).toHaveValue("read it");
    expect(transcript()).not.toHaveTextContent("read it");
    // It can be sent again: not "ended".
    expect(screen.getByText(LINE)).toBeInTheDocument();
  });

  it("nor when the conversation was open before", async () => {
    const net = server({ messages: {}, submit: () => json({ termination_reason: "goal-satisfied", turns_taken: 1 }) });
    let checking = false;
    const controls = later();
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith("/agent-controls") && checking ? controls.promise : net.fetch(input, init)) as typeof globalThis.fetch;
    start({ fetch });
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "first" } });
    fireEvent.submit(box()!.closest("form")!);
    await waitFor(() => expect(net.calls).toContain("submit new"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop" })).toBeNull());
    fireEvent.change(document.querySelector<HTMLInputElement>('input[type="file"]')!, { target: { files: [new File(["x"], "a.txt", { type: "text/plain" })] } });
    await waitFor(() => expect(document.querySelector(".attachment-name")).toBeInTheDocument());
    await flush();
    checking = true;
    say("read it");
    press("Stop");
    await waitFor(() => expect(net.calls).toContain("cancel new"));
    controls.resolve(json({}, 404));
    await flush();

    expect(net.calls).toEqual(["events new", "submit new", "cancel new"]);
    expect(box()).toHaveValue("read it");
    expect(transcript()).not.toHaveTextContent("read it");
  });
});

describe("after Stop on a server that stores nothing", () => {
  const NOTHING = { ...EMPTY, stored: false };

  it("does not promise what cannot be, and asks only once", async () => {
    const net = server({ messages: { new: () => json(NOTHING) } });
    await stopped(net);

    expect(await screen.findByText(ENDED)).toBeInTheDocument();
    expect(box()).toBeDisabled();
    expect(screen.queryByText(LINE)).toBeNull();
    expect(net.all.filter((call) => call.endsWith("/messages"))).toHaveLength(1);

    press("Start a new chat");
    say("again");
    await waitFor(() => expect(net.submits).toHaveLength(2));
    press("Stop");
    expect(await screen.findByText(ENDED)).toBeInTheDocument();
    expect(net.all.filter((call) => call.endsWith("/messages"))).toHaveLength(1);
  });

  it("finds out from the opening when it could not be asked", async () => {
    const net = server({ messages: { new: () => json({}, 500) }, open: [() => json({}, 404)] });
    await stopped(net);
    await flush();
    expect(box()).toBeEnabled();
    say("second");

    expect(await screen.findByText(ENDED)).toBeInTheDocument();
    expect(box()).toHaveValue("second");
  });
});

describe("a page that is closed while a conversation is opened", () => {
  it("leaves its release to the next page of the tab", async () => {
    await sending(server({ open: [() => later().promise] }));
    act(() => void window.dispatchEvent(new Event("pagehide")));
    expect(sessionStorage.getItem("loopplane.liveSession")).toBe("old");
  });
});
