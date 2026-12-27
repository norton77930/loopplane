// Forking a conversation (ADR 0029 D11/D12/D15, #152), through the real client, host and App over a
// stubbed network that answers when the test says so.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { oldConversation } from "../../../../packages/cowork-presentation/src/__fixtures__/oldConversation";
import { ApiClient } from "../api/client";
import type { SessionMessagesView, SessionSummary } from "../api/types";
import { App } from "../App";
import { ToastProvider } from "../components/Toast";
import { I18nProvider } from "../i18n/i18n";

const LINE = "Your message goes on in this conversation. The cost starts from zero.";
const OPENING = "Opening this conversation. This can take a few seconds…";
const DIVIDER = "New from here";
const UNFINISHED = "This answer is not finished yet, so no branch was made. Wait until it is, then try again.";
const UNSUPPORTED = "No branch was made: this server cannot make branches. This conversation is unchanged.";
const FAILED = "No branch was made because of an error. This conversation is unchanged; try again.";
const ENDED = "This conversation has ended and cannot take new messages.";
const DISCONNECTED = "Disconnected — please retry.";
const SONNET = "claude-sonnet-5-5";
const OPUS = "claude-opus-5-5";

const DAY = 24 * 60 * 60_000;
const ago = (days: number) => new Date(Date.now() - days * DAY);
// Its runs have the records 2 to 8, 9 to 11, 12 to 13 and 14 to 22.
const READ = oldConversation("en", ago(3)) as SessionMessagesView;
type Item = SessionMessagesView["items"][number];
const upTo = (position: number) => READ.items.filter((item) => item.position <= position);
const conversation = (items: Item[], more: Partial<SessionMessagesView> = {}): SessionMessagesView => ({ ...READ, items, ...more });
const FIRST_ANSWER = "Updating the lockfile and committing it solves this.";
const LAST_ANSWER = "The lockfile is updated and the build passes.";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const DONE = () => json({ termination_reason: "natural-completion", turns_taken: 1 });

const row = (session_id: string, label: string | null, days: number, more: Partial<SessionSummary> = {}): SessionSummary => ({
  session_id, label, last_active_at: ago(days).toISOString(), created_at: ago(days).toISOString(), starred: false, model: SONNET, ...more,
});
const branchOf = (origin: string, label = "Alpha", session_id = "branch") => row(session_id, label, 0, { forked_from_session_id: origin });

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
type Answer = Response | Promise<Response>;

interface Options {
  rows?: SessionSummary[];
  messages?: Record<string, () => Answer>;
  /** What each `/fork` answers, in order; the last one again after that. Left out: it makes "branch". */
  fork?: Array<() => Answer>;
  open?: () => Answer;
  submit?: () => Answer;
  list?: (rows: SessionSummary[]) => Answer;
}

function server({ rows = [row("other", "Beta", 1), row("old", "Alpha", 3)], messages = {}, fork, open, submit, list }: Options = {}) {
  const net = {
    rows,
    /** The calls about one conversation and its list that count here, in order. */
    calls: [] as string[],
    sequences: [] as number[],
    streams: [] as Array<{ id: string; emit: (type: string, payload: unknown) => void }>,
  };
  let forks = 0;
  const fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    const [, id, what] = /^\/v1\/sessions\/([^/?]+)\/(\w+)/.exec(path) ?? [];
    if (id && ["fork", "messages", "open", "submit", "cancel"].includes(what!)) net.calls.push(`${what} ${id}`);
    if (method === "GET" && path === "/v1/sessions") {
      net.calls.push("list");
      return list?.(net.rows) ?? json(net.rows);
    }
    if (path.startsWith("/v1/sessions/search")) return json(net.rows.filter((each) => each.session_id === "other"));
    if (method === "POST" && path === "/v1/sessions") return json({ session_id: "new" });
    if (method === "DELETE") {
      net.rows = net.rows.filter((each) => !path.endsWith(each.session_id));
      return json({ resolved: true });
    }
    if (what === "messages") {
      const known: Record<string, () => Answer> = { old: () => json(READ), branch: () => json(conversation(upTo(8))), other: () => json(conversation([])), ...messages };
      return known[id!]?.() ?? json({}, 404);
    }
    if (what === "fork") {
      net.sequences.push(JSON.parse(String(init?.body)).sequence);
      if (fork) return fork[Math.min(forks++, fork.length - 1)]!();
      return made(net, id);
    }
    if (what === "open") return open?.() ?? json({ session_id: id, model: SONNET });
    if (what === "submit") return submit?.() ?? DONE();
    if (["cancel", "approvals", "questions"].includes(what!)) return json({ resolved: true });
    if (what === "cost") return json({ session_id: id, usd_spent: "0.004" });
    if (what === "events") {
      let controller!: ReadableStreamDefaultController<Uint8Array>;
      const body = new ReadableStream<Uint8Array>({ start: (each) => void (controller = each) });
      net.streams.push({
        id: id!,
        emit: (type, payload) => controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ type, payload, occurred_at: new Date().toISOString() })}\n\n`)),
      });
      return new Response(body, { status: 200 });
    }
    if (path === "/v1/models") return json([{ id: SONNET, label: SONNET }, { id: OPUS, label: OPUS }]);
    return json(method === "PATCH" ? { resolved: true } : {}, method === "PATCH" ? 200 : 404);
  }) as typeof globalThis.fetch;
  return Object.assign(net, { fetch });
}
type Net = ReturnType<typeof server>;
/** The branch is there: on top of the list from now on. */
function made(net: { rows: SessionSummary[] }, origin = "old") {
  net.rows = [branchOf(origin), ...net.rows];
  return json({ session_id: "branch" });
}

const onUnauthorized = vi.fn();
const start = (net: Net) =>
  render(
    <I18nProvider>
      <ToastProvider>
        <App client={new ApiClient({ fetch: net.fetch })} onUnauthorized={onUnauthorized} />
      </ToastProvider>
    </I18nProvider>,
  );
const flush = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));
const panel = () => within(document.querySelector<HTMLElement>(".conversation-panel")!);
/** By its accessible name: that of a branch ends with "Branch". */
const select = async (name: string) => fireEvent.click(await panel().findByRole("button", { name }));
const listed = () => [...document.querySelectorAll(".conversation-open")].map((each) => each.getAttribute("aria-label"));
const box = () => screen.queryByLabelText<HTMLTextAreaElement>("prompt");
const say = (text: string) => {
  fireEvent.change(box()!, { target: { value: text } });
  fireEvent.submit(box()!.closest("form")!);
};
const transcript = () => screen.getByTestId("messages");
const header = () => within(document.querySelector<HTMLElement>(".chat-header")!);
const banners = () => [...document.querySelectorAll(".error-banner")].map((each) => each.textContent);
const newConversation = () => fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]!);
/** Press Fork at the message that says `text`. */
const forkAt = (text: string | RegExp) => {
  const message = within(transcript()).getByText(text).closest(".message")! as HTMLElement;
  fireEvent.click(within(message).getByRole("button", { name: "Fork" }));
};
const answered = (net: Net, times = 1) => waitFor(() => expect(net.sequences).toHaveLength(times));

async function read(net: Net) {
  const view = start(net);
  await select("Alpha");
  await screen.findByText(LINE);
  net.calls.length = 0;
  return view;
}
/** The branch of Alpha that ends with its first answer is made and shown. */
async function branched(net: Net) {
  const view = await read(net);
  forkAt(/solves this/);
  await header().findByText("Alpha", { selector: "button" });
  await screen.findByText(LINE);
  net.calls.length = 0;
  return view;
}
/** Alpha is read, and a message in it is being answered. */
async function running(net: Net) {
  const view = await read(net);
  say("go on");
  await waitFor(() => expect(net.calls).toContain("submit old"));
  net.streams[0]!.emit("assistant-output-increment", { text: "Half" });
  await screen.findByText("Half");
  net.calls.length = 0;
  return view;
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

describe("Fork", () => {
  it("shows the new conversation up to the chosen reply, with the focus in the box, also from one that is only read", async () => {
    const net = server();
    await read(net);
    forkAt(/solves this/);
    await waitFor(() => expect(box()).toHaveFocus());

    expect(net.sequences).toEqual([7]);
    expect(net.calls).toEqual(["fork old", "list", "messages branch"]);
    expect(transcript()).toHaveTextContent(FIRST_ANSWER);
    expect(transcript()).not.toHaveTextContent("List the other packages that differ.");
    expect(screen.getByText(LINE)).toBeInTheDocument();
    expect(box()).toBeEnabled();
    expect(header().getByRole("heading")).toHaveTextContent("Alpha");
    expect(header().getByText("Alpha", { selector: "button" }).parentElement).toHaveTextContent("Branch of “Alpha”");
    expect(listed()).toEqual(["Alpha — Branch", "Beta", "Alpha"]);
    expect(screen.queryByText(DIVIDER)).toBeNull();
    expect(banners()).toEqual([]);
  });

  it("leads back to the first conversation with one click, and the focus into its box", async () => {
    const net = server();
    await branched(net);
    fireEvent.click(header().getByRole("button", { name: "Go to the first conversation: Alpha" }));
    await screen.findByText(new RegExp(LAST_ANSWER));

    expect(box()).toHaveFocus();
    expect(header().queryByText(/Branch of/)).toBeNull();
    // Selected in the list, a conversation leaves the focus there.
    const chosen = panel().getByRole("button", { name: "Alpha — Branch" });
    chosen.focus();
    fireEvent.click(chosen);
    await screen.findByText(LINE);
    expect(box()).not.toHaveFocus();
  });

  it("sends the number of the record, also for what was written on here after reading, stopping and opening again", async () => {
    const at = new Date().toISOString();
    const said = (position: number, role: "user" | "assistant", text: string): Item => ({ position, recorded_at: at, role, blocks: [{ kind: "text", text }] });
    const ended = (position: number, reason: string): Item => ({ position, recorded_at: at, ended: reason, turns_taken: 1 });
    const since = [said(23, "user", "go on"), said(24, "assistant", "Half"), ended(25, "cancelled"), said(26, "user", "go on"), said(27, "assistant", "Whole"), ended(28, "natural-completion")];
    let records = READ.items;
    const submits = [later(), later()];
    let sent = 0;
    const net = server({
      messages: { old: () => json(conversation(records)) },
      submit: () => submits[sent++]!.promise,
      fork: [() => json({ detail: "x" }, 500)],
    });
    await running(net);
    records = [...READ.items, ...since];
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText(LINE);
    say("go on");
    await waitFor(() => expect(net.streams).toHaveLength(2));
    net.streams[1]!.emit("assistant-output-increment", { text: "Whole" });
    await screen.findByText("Whole");
    submits[1]!.resolve(DONE());
    await waitFor(() => expect(header().getByRole("status")).toHaveTextContent("Ended"));

    for (const [text, sequence] of [[/solves this/, 7], ["Please finish the list.", 12], ["Half", 23], ["Whole", 26]] as const) {
      net.sequences.length = 0;
      forkAt(text);
      await answered(net);
      expect(net.sequences).toEqual([sequence]);
      await flush();
    }
  });

  it("asks once for two clicks, also while the list is read", async () => {
    const [answer, list] = [later(), later()];
    let held = false;
    const net = server({ fork: [() => answer.promise], list: (rows) => (held ? list.promise : json(rows)) });
    await read(net);
    forkAt(/solves this/);
    forkAt(/solves this/);
    held = true;
    answer.resolve(made(net));
    await waitFor(() => expect(net.calls).toContain("list"));
    forkAt(/solves this/);
    list.resolve(json(net.rows));
    await header().findByText("Alpha", { selector: "button" });

    expect(net.sequences).toEqual([7]);
  });

  it("is not offered on the reply that is being written; elsewhere it ends that run, as leaving does", async () => {
    const net = server({ submit: () => later().promise });
    await running(net);
    const half = screen.getByText("Half").closest<HTMLElement>(".message")!;
    expect(within(half).queryByRole("button", { name: "Fork" })).toBeNull();
    forkAt(/solves this/);
    await screen.findByText(LINE);

    expect(net.calls.slice(0, 2)).toEqual(["fork old", "list"]);
    expect(net.calls).toContain("cancel old");
    expect(header().getByRole("status")).toBeEmptyDOMElement();
  });

  it("keeps the new conversation in the list when an older list comes in late", async () => {
    const old = later();
    let hold = false;
    const net = server({ list: (rows) => (hold ? old.promise : json(rows)) });
    await read(net);
    hold = true;
    // Renaming reads the list again.
    fireEvent.click(within(panel().getByRole("button", { name: "Beta" }).closest("li")!).getByRole("button", { name: "Conversation menu" }));
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Rename conversation" }), { key: "Enter" });
    await waitFor(() => expect(net.calls).toContain("list"));
    hold = false;
    const before = [...net.rows];
    forkAt(/solves this/);
    await screen.findByText(LINE);
    old.resolve(json(before));
    await flush();

    expect(listed()).toContain("Alpha — Branch");
  });
});

describe("an answer to Fork that comes after the person went elsewhere", () => {
  it.each([
    ["another conversation", () => select("Beta"), "messages other"],
    ["a new chat", async () => newConversation(), null],
  ])("leaves %s where it is, and only reads the list again", async (_, leave, reads) => {
    const answer = later();
    const net = server({ fork: [() => answer.promise] });
    await read(net);
    forkAt(/solves this/);
    await answered(net);
    await leave();
    await flush();
    const focused = document.activeElement;
    answer.resolve(made(net));
    await panel().findByRole("button", { name: "Alpha — Branch" });
    await flush();

    expect(net.calls).toEqual(["fork old", ...(reads ? [reads] : []), "list"]);
    expect(document.activeElement).toBe(focused);
    expect(header().queryByText(/Branch of/)).toBeNull();
  });

  it("opens no branch there while another Fork, made there, is under way", async () => {
    const answer = later();
    const second = () => {
      net.rows = [branchOf("other", "Beta", "second"), ...net.rows];
      return json({ session_id: "second" });
    };
    const net = server({
      messages: { other: () => json(conversation(upTo(8))), second: () => json(conversation(upTo(8))) },
      fork: [() => answer.promise, second],
    });
    await read(net);
    forkAt(/solves this/);
    await answered(net);
    await select("Beta");
    await screen.findByText(LINE);
    forkAt(/solves this/);
    await answered(net, 2);
    expect(await header().findByText("Beta", { selector: "button" })).toBeInTheDocument();
    answer.resolve(made(net));
    await panel().findByRole("button", { name: "Alpha — Branch" });
    await flush();

    expect(header().getByText("Beta", { selector: "button" })).toBeInTheDocument();
    expect(net.calls).not.toContain("messages branch");
  });

  it("says nothing there about a failure", async () => {
    const answer = later();
    const net = server({ fork: [() => answer.promise] });
    await read(net);
    forkAt(/solves this/);
    await answered(net);
    await select("Beta");
    answer.resolve(json({ detail: "boom" }, 500));
    await flush();
    await flush();

    expect(banners()).toEqual([]);
  });

  it("opens nothing once the page is gone", async () => {
    const answer = later();
    const net = server({ fork: [() => answer.promise] });
    const view = await read(net);
    forkAt(/solves this/);
    await answered(net);
    view.unmount();
    answer.resolve(made(net));
    await flush();
    await flush();

    expect(net.calls).not.toContain("messages branch");
  });
});

describe("an answer to Fork that comes after the person went on in the first conversation", () => {
  const conflict = () => json({ detail: "a run is already active" }, 409);
  /** The branch is listed, and the page did not go to it. */
  async function onlyListed(net: Net, name = "Alpha — Branch") {
    await panel().findByRole("button", { name });
    await flush();
    expect(net.calls).not.toContain("messages branch");
    expect(header().queryByText(/Branch of/)).toBeNull();
  }

  it("lets the answer that is being made again go on", async () => {
    const answer = later();
    let submits = 0;
    const net = server({
      rows: [row("new", "hello", 0)],
      messages: { new: () => json(conversation([{ position: 2, recorded_at: new Date().toISOString(), role: "user", blocks: [{ kind: "text", text: "hello" }] }], { open: true })) },
      submit: () => (submits++ ? later().promise : DONE()),
      fork: [() => answer.promise],
    });
    start(net);
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "hello" } });
    fireEvent.submit(box()!.closest("form")!);
    await waitFor(() => expect(header().getByRole("status")).toHaveTextContent("Ended"));
    act(() => net.streams[0]!.emit("assistant-output-increment", { text: "Hi" }));
    await screen.findByText("Hi");
    forkAt("hello");
    await answered(net);
    fireEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    await waitFor(() => expect(submits).toBe(2));
    net.rows = [branchOf("new", "hello"), ...net.rows];
    answer.resolve(json({ session_id: "branch" }));
    await onlyListed(net, "hello — Branch");

    expect(net.calls).not.toContain("cancel new");
    expect(within(transcript()).getAllByText("hello")).toHaveLength(2);
    expect(header().getByRole("status")).toHaveTextContent("Running");
  });

  it.each([
    ["was allowed to go on", "approval-requested", { request_id: "r1", tool_name: "note" }, ["Allow"]],
    ["got its answer", "question-asked", { request_id: "q1", questions: [{ text: "Which one?", options: ["The first"] }] }, ["The first", "Send"]],
  ])("does not end the run that %s", async (_, type, payload, controls) => {
    const answer = later();
    const net = server({ fork: [() => answer.promise], submit: () => later().promise });
    await running(net);
    forkAt(/solves this/);
    await answered(net);
    act(() => net.streams[0]!.emit(type, payload));
    for (const name of controls) fireEvent.click(await screen.findByRole(/first/.test(name) ? "radio" : "button", { name }));
    await flush();
    answer.resolve(made(net));

    await onlyListed(net);
    expect(net.calls).not.toContain("cancel old");
  });

  it("lets a message go into a conversation that was only read", async () => {
    const [answer, open] = [later(), later()];
    const net = server({ fork: [() => answer.promise], open: () => open.promise, submit: () => later().promise });
    await read(net);
    forkAt(/solves this/);
    await answered(net);
    say("go on");
    await waitFor(() => expect(net.calls).toContain("open old"));
    answer.resolve(made(net));
    await onlyListed(net);
    expect(box()).toHaveValue("");
    open.resolve(json({ session_id: "old", model: SONNET }));

    await waitFor(() => expect(net.calls).toContain("submit old"));
    expect(transcript()).toHaveTextContent("go on");
    expect(net.calls).not.toContain("cancel old");
  });

  it("stays behind the settings", async () => {
    const answer = later();
    const net = server({ fork: [() => answer.promise] });
    await read(net);
    forkAt(/solves this/);
    await answered(net);
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    answer.resolve(made(net));
    await waitFor(() => expect(net.calls).toContain("list"));
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));

    await onlyListed(net);
    expect(transcript()).toHaveTextContent(LAST_ANSWER);
  });

  it("does not stop another conversation from being ended for the message", async () => {
    const [answer, list] = [later(), later()];
    let opens = 0;
    let hold = false;
    const net = server({
      fork: [() => answer.promise],
      open: () => (opens++ ? json({ session_id: "old", model: SONNET }) : conflict()),
      submit: () => later().promise,
      list: (rows) => {
        if (!hold) return json(rows);
        hold = false;
        return list.promise;
      },
    });
    await read(net);
    say("go on");
    const end = await screen.findByRole("button", { name: "End it and send" });
    forkAt(/solves this/);
    await answered(net);
    const before = [...net.rows];
    hold = true;
    fireEvent.click(end);
    answer.resolve(made(net));
    await onlyListed(net);
    list.resolve(json(before));

    await waitFor(() => expect(net.calls).toContain("submit old"));
    expect(net.calls).toContain("cancel other");
  });

  it("says nothing about a failure", async () => {
    const answer = later();
    const net = server({ fork: [() => answer.promise], submit: () => later().promise });
    await read(net);
    forkAt(/solves this/);
    await answered(net);
    say("go on");
    await waitFor(() => expect(net.calls).toContain("submit old"));
    answer.resolve(json({ detail: "boom" }, 500));
    await flush();
    await flush();

    expect(banners()).toEqual([]);
  });
});

describe("when no branch can be made", () => {
  const refused = (detail: string) => () => json({ detail }, 400);

  it.each([
    ["the run has not ended", refused("the conversation cannot be forked there"), UNFINISHED],
    ["the server cannot", refused("this server cannot fork conversations"), UNSUPPORTED],
    ["another refusal", refused("something new"), FAILED],
    ["an error", () => json({ detail: "boom" }, 500), FAILED],
    ["no answer", () => Promise.reject(new TypeError("Failed to fetch")), DISCONNECTED],
  ])("says why and changes nothing else: %s", async (_, answer, words) => {
    const net = server({ fork: [answer] });
    await read(net);
    const before = transcript().innerHTML;
    forkAt(/solves this/);
    await waitFor(() => expect(banners()).toHaveLength(1));

    expect(banners()[0]).toContain(words);
    expect(document.querySelector(".error-banner button")).toBeNull();
    expect(transcript().innerHTML).toBe(before);
    expect(screen.getByText(LINE)).toBeInTheDocument();
    expect(box()).toBeEnabled();
    expect(header().getByRole("status")).toBeEmptyDOMElement();
    expect(net.calls).toEqual(["fork old"]);
  });

  it("goes to the login with what was typed when the token is refused", async () => {
    const net = server({ fork: [() => json({}, 401)] });
    await read(net);
    fireEvent.change(box()!, { target: { value: "half typed" } });
    forkAt(/solves this/);

    await waitFor(() => expect(onUnauthorized).toHaveBeenCalledWith("half typed", []));
  });

  it("says that a conversation which is gone has ended, and reads the list again", async () => {
    const net = server({ fork: [() => json({}, 404)] });
    await read(net);
    forkAt(/solves this/);
    await screen.findByText(ENDED);

    await waitFor(() => expect(net.calls).toEqual(["fork old", "list"]));
    expect(box()).toBeDisabled();
  });

  it.each([
    ["an error", () => json({}, 500), FAILED],
    ["no answer", () => Promise.reject(new TypeError("Failed to fetch")), DISCONNECTED],
    ["a 404", () => json({}, 404), ENDED],
  ])("lets a run under way go on: %s", async (_, answer, words) => {
    const net = server({ submit: () => later().promise, fork: [answer] });
    await running(net);
    forkAt(/solves this/);
    await waitFor(() => expect(banners()).toHaveLength(1));

    expect(banners()[0]).toContain(words);
    expect(header().getByRole("status")).toHaveTextContent("Running");
    expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled();
    act(() => net.streams[0]!.emit("assistant-output-increment", { text: " and more" }));
    expect(await screen.findByText("Half and more")).toBeInTheDocument();
    expect(net.calls).not.toContain("cancel old");
  });

  it.each([
    ["the next Fork", async () => forkAt(/solves this/)],
    ["a message", async () => say("go on")],
    ["a selection", () => select("Beta")],
    ["a new chat", async () => newConversation()],
  ])("takes the notice away with %s", async (_, act_) => {
    const net = server({ fork: [() => json({}, 500), () => later().promise] });
    await read(net);
    forkAt(/solves this/);
    await screen.findByText(FAILED);
    await act_();
    await flush();

    expect(screen.queryByText(FAILED)).toBeNull();
  });

  it("says so beside a message that did not go, which keeps its button", async () => {
    const net = server({ fork: [() => json({}, 500)], open: () => json({ detail: "a run is already active" }, 409) });
    await read(net);
    say("go on");
    await screen.findByRole("button", { name: "End it and send" });
    forkAt(/solves this/);
    await screen.findByText(FAILED);

    expect(banners()).toHaveLength(2);
    expect(screen.getByRole("button", { name: "End it and send" })).toBeInTheDocument();
  });

  it("is not offered on a message that did not arrive, whatever another tab said", async () => {
    const net = server({ submit: () => json({}, 500) });
    await read(net);
    say("go on");
    await waitFor(() => expect(banners()).toHaveLength(1));
    const message = within(transcript()).getByText("go on").closest<HTMLElement>(".message")!;

    expect(within(message).queryByRole("button", { name: "Fork" })).toBeNull();
  });

  describe("in a conversation that was written here", () => {
    async function pressed(net: Net) {
      start(net);
      fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "hello" } });
      fireEvent.submit(box()!.closest("form")!);
      await waitFor(() => expect(header().getByRole("status")).toHaveTextContent("Ended"));
      net.calls.length = 0;
      forkAt("hello");
    }
    async function written(net: Net) {
      await pressed(net);
      await waitFor(() => expect(banners()).toHaveLength(1));
      expect(net.sequences).toEqual([]);
      expect(net.calls.filter((call) => call !== "list")).toEqual(["messages new"]);
    }

    it("asks for no branch where the server keeps no records", async () => {
      await written(server({ messages: { new: () => json(conversation([], { stored: false, open: true })) } }));
      expect(banners()).toEqual([UNSUPPORTED]);
    });

    it("goes to the login when its records are refused", async () => {
      await pressed(server({ messages: { new: () => json({}, 401) } }));
      await waitFor(() => expect(onUnauthorized).toHaveBeenCalledTimes(1));
    });

    it("says that it has ended when it is gone", async () => {
      await written(server({ messages: { new: () => json({}, 404) } }));
      expect(banners()[0]).toContain(ENDED);
    });

    it("asks for none while the message has no record", async () => {
      await written(server({ messages: { new: () => json(conversation([], { open: true })) } }));
      expect(banners()).toEqual([UNFINISHED]);
    });
  });
});

describe("a branch", () => {
  it("starts with its first message: the line of the opening, then its time under the divider", async () => {
    const [answer, end] = [later(), later()];
    const net = server({ open: () => answer.promise, submit: () => end.promise });
    await branched(net);
    say("go another way");
    await waitFor(() => expect(net.calls).toEqual(["open branch"]));
    expect(transcript().lastElementChild).toHaveTextContent(`${OPENING}go another way`);
    expect(screen.queryByText(DIVIDER)).toBeNull();
    answer.resolve(json({ session_id: "branch", model: SONNET }));
    await waitFor(() => expect(net.calls).toContain("submit branch"));

    const divider = screen.getByText(DIVIDER).parentElement!;
    expect(divider.previousElementSibling).toHaveTextContent(FIRST_ANSWER);
    expect(divider.nextElementSibling).toHaveTextContent(/^\w{3}, \w{3} \d+ \d\d:\d\dgo another way/);
    expect(transcript()).not.toHaveTextContent("Opened again");
    expect(box()).toHaveAttribute("placeholder", "Message LoopPlane...");
    end.resolve(DONE());
    expect(await header().findByText("$0.004")).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/since opened again/i);
  });

  it("is shown as one also when the list cannot be read", async () => {
    let broken = false;
    const net = server({ list: (rows) => (broken ? json({}, 500) : json(rows)), submit: () => later().promise });
    await read(net);
    broken = true;
    forkAt(/solves this/);
    await screen.findByText(LINE);
    expect(header().getByRole("heading")).toHaveTextContent("Alpha");
    expect(header().getByText("Alpha", { selector: "button" }).parentElement).toHaveTextContent("Branch of “Alpha”");
    say("go another way");
    await waitFor(() => expect(net.calls).toContain("submit branch"));

    expect(screen.getByText(DIVIDER)).toBeInTheDocument();
    expect(transcript()).not.toHaveTextContent("Opened again");
  });

  it("names the model that answers there when it is another than was shown", async () => {
    const net = server({ open: () => json({ session_id: "branch", model: OPUS }) });
    await branched(net);
    say("go another way");
    const line = await screen.findByText(/Now with/);

    expect(line).toHaveTextContent(`Now with ${OPUS}, before ${SONNET}`);
    expect(transcript()).not.toHaveTextContent("Opened again");
  });

  it("is opened again after that, as every conversation", async () => {
    const net = server({ submit: () => later().promise });
    await branched(net);
    say("go another way");
    await waitFor(() => expect(net.calls).toContain("submit branch"));
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText(LINE);
    say("and on");

    expect(await screen.findByText(/Opened again/)).toBeInTheDocument();
    expect(screen.getAllByText(DIVIDER)).toHaveLength(1);
  });

  it("still shows where the new part begins when it is read again, and is then opened again", async () => {
    const at = new Date().toISOString();
    const net = server({
      rows: [{ ...branchOf("old"), created_at: ago(1).toISOString() }, row("old", "Alpha", 3)],
      messages: {
        branch: () => json(conversation([...upTo(8), { position: 9, recorded_at: at, role: "user", blocks: [{ kind: "text", text: "mine" }] }, { position: 10, recorded_at: at, ended: "natural-completion", turns_taken: 1 }])),
      },
    });
    start(net);
    await select("Alpha — Branch");
    const divider = (await screen.findByText(DIVIDER)).parentElement!;
    expect(divider.nextElementSibling).toHaveTextContent(/\d\d:\d\dmine/);
    say("and on");

    expect(await screen.findByText(/Opened again/)).toBeInTheDocument();
    expect(screen.getAllByText(DIVIDER)).toHaveLength(1);
  });

  it("from before this, with nothing copied, has its mark and origin but no divider", async () => {
    const net = server({ rows: [branchOf("old", "Gamma"), row("old", "Alpha", 3)], messages: { branch: () => json(conversation([])) } });
    start(net);
    await select("Gamma — Branch");
    await screen.findByText("Nothing was said in this conversation");
    expect(header().getByText("Alpha", { selector: "button" })).toBeInTheDocument();
    say("the first word");
    await waitFor(() => expect(net.calls).toContain("submit branch"));

    expect(screen.queryByText(DIVIDER)).toBeNull();
    expect(transcript()).not.toHaveTextContent("Opened again");
  });

  it("of a branch names the one it was made from", async () => {
    const net = server({
      rows: [branchOf("branch", "Third", "third"), branchOf("old", "Second"), row("old", "Alpha", 3)],
      messages: { third: () => json(conversation(upTo(8))) },
    });
    start(net);
    await select("Third — Branch");
    fireEvent.click(await header().findByRole("button", { name: "Go to the first conversation: Second" }));

    expect(await header().findByRole("button", { name: "Go to the first conversation: Alpha" })).toBeInTheDocument();
  });

  it("says so without a link when its original is deleted meanwhile", async () => {
    const net = server();
    await branched(net);
    const original = within(panel().getByRole("button", { name: "Alpha" }).closest("li")!);
    fireEvent.click(original.getByRole("button", { name: "Conversation menu" }));
    fireEvent.click(original.getByRole("button", { name: "Delete" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));

    expect(await header().findByText("Branch of a deleted conversation")).toBeInTheDocument();
    expect(header().queryByRole("button", { name: /Go to the first/ })).toBeNull();
    expect(transcript()).toHaveTextContent(FIRST_ANSWER);
  });

  it("keeps its name and origin while a search shows neither", async () => {
    const net = server();
    await branched(net);
    fireEvent.change(screen.getByLabelText("Search conversations"), { target: { value: "beta" } });
    await screen.findByText("1 result");

    expect(header().getByRole("heading")).toHaveTextContent("Alpha");
    expect(header().getByText("Alpha", { selector: "button" })).toBeInTheDocument();
  });

  it("is made and shown while a search is typed", async () => {
    const net = server();
    await read(net);
    fireEvent.change(screen.getByLabelText("Search conversations"), { target: { value: "beta" } });
    await screen.findByText("1 result");
    forkAt(/solves this/);

    expect(await header().findByText("Alpha", { selector: "button" })).toBeInTheDocument();
  });
});
