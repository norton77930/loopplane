// N1: how a run's end reaches the screen when the session stream never carries
// `run-terminated`. The fake network copies the web API's behaviour: POST /cancel
// closes the session, which unbinds the event sink and closes the SSE body before
// the loop emits its terminal event; the pending POST /submit then answers with
// the run's outcome (RunResult). Nothing here fakes the client or the host.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ApiClient } from "../api/client";
import { App } from "../App";

const enc = new TextEncoder();
const frame = (event: unknown) => enc.encode(`data: ${JSON.stringify(event)}\n\n`);
const increment = (text: string) => ({
  type: "assistant-output-increment",
  payload: { text, turn_index: 0 },
});
const runResult = (reason: string, turns: number) => ({
  session_id: "s1",
  termination_reason: reason,
  turns_taken: turns,
  history: [],
  consumer_failures: [],
});
const json = (body: unknown, status = 200) =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );

interface FakeServer {
  fetch: typeof fetch;
  /** Push one SSE frame onto the open events stream. */
  emit: (event: unknown) => void;
  /** Close the events stream cleanly, as the server does when the session closes. */
  closeStream: () => void;
  /** Fail the events stream, as a dropped connection does. */
  dropStream: () => void;
  /** Answer the oldest pending submit. */
  settleSubmit: (body: unknown) => void;
  submits: string[];
  cancels: number;
}

function fakeServer({ cancelSettlesSubmit = true, sessions = [] as unknown[] } = {}): FakeServer {
  let stream: ReadableStreamDefaultController<Uint8Array> | null = null;
  const pendingSubmits: Array<(body: unknown) => void> = [];
  const server: FakeServer = {
    submits: [],
    cancels: 0,
    emit: (event) => stream?.enqueue(frame(event)),
    closeStream: () => stream?.close(),
    dropStream: () => stream?.error(new TypeError("network error")),
    settleSubmit: (body) => pendingSubmits.shift()?.(body),
    fetch: ((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url.endsWith("/v1/sessions")) return json({ session_id: "s1" });
      if (method === "GET" && url.endsWith("/v1/sessions")) return json(sessions);
      if (method === "PATCH") return json({ resolved: true });
      if (url.endsWith("/s1/events")) {
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            stream = controller;
          },
        });
        return Promise.resolve(new Response(body, { status: 200 }));
      }
      if (url.endsWith("/s1/submit")) {
        server.submits.push(JSON.parse(String(init?.body)).prompt);
        return new Promise<Response>((resolve) => {
          pendingSubmits.push((body) => resolve(new Response(JSON.stringify(body), { status: 200 })));
        });
      }
      if (url.endsWith("/s1/cancel")) {
        server.cancels += 1;
        // The session closes: the sink is unbound, the SSE body ends, no terminal frame.
        stream?.close();
        if (cancelSettlesSubmit) {
          queueMicrotask(() => server.settleSubmit(runResult("cancelled", 0)));
        }
        return json({ resolved: true });
      }
      return json({ detail: "not found" }, 404);
    }) as typeof fetch,
  };
  return server;
}

function sendPrompt(text: string) {
  const prompt = screen.getByLabelText("prompt");
  fireEvent.change(prompt, { target: { value: text } });
  const form = prompt.closest("form");
  if (!form) throw new Error("composer form is missing");
  fireEvent.submit(form);
}

const status = () => screen.getByRole("status");

describe("App run ending (N1)", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("leaves Running after Stop although the stream closes without run-terminated", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("stream a long answer");
    await waitFor(() => expect(server.submits).toEqual(["stream a long answer"]));
    server.emit(increment("partial "));
    await screen.findByText(/partial/);
    expect(status()).toHaveTextContent("Running");

    fireEvent.click(screen.getByRole("button", { name: "Stop" }));

    await waitFor(() => expect(status()).not.toHaveTextContent("Running"));
    expect(server.cancels).toBe(1);
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.getByTestId("run-ending")).toHaveTextContent("Stopped by you");
    // Cancel closed the session: the next message opens it again.
    expect(screen.queryByText(/has ended and cannot take new messages/)).toBeNull();
    expect(screen.getByText(/^Your message goes on in this conversation\./)).toBeInTheDocument();
  });

  it("ends the run on the confirmed Stop while the submit is still pending, then fills in the turns", async () => {
    // A tool still running holds the submit open; the confirmation alone must end the run.
    const server = fakeServer({ cancelSettlesSubmit: false });
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("run a slow tool");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("working "));
    await screen.findByText(/working/);

    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.getByTestId("run-ending")).toHaveTextContent("Stopped by you");
    expect(screen.getByTestId("run-ending")).not.toHaveTextContent("turn");

    server.settleSubmit(runResult("cancelled", 2));
    await waitFor(() => expect(screen.getByTestId("run-ending")).toHaveTextContent("2 turns"));
    expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
  });

  it("does not end a run because its stream closed; the submit's outcome ends it", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("hello");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("hi "));
    await screen.findByText(/hi/);

    server.closeStream();
    // A closed stream alone proves nothing about the run: no timer, no guess.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(status()).toHaveTextContent("Running");

    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));
    expect(screen.getByTestId("run-ending")).toHaveTextContent("Completed");
    expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
    // A run that completed does not close the session.
    expect(screen.queryByText(/has ended and cannot take new messages/)).toBeNull();
  });

  it("keeps the disconnected state and its Retry when the stream drops mid-run", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("hello");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("hi "));
    await screen.findByText(/hi/);

    server.dropStream();
    const banner = await screen.findByRole("alert");
    expect(banner).toHaveTextContent("Disconnected");
    expect(status()).not.toHaveTextContent("Ended");
    expect(screen.queryByTestId("run-ending")).toBeNull();
    expect(screen.queryByText(/has ended and cannot take new messages/)).toBeNull();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    // A conversation this tab opened itself still takes a message.
    expect(screen.getByLabelText("prompt")).toBeEnabled();
  });

  it("shows one ending when the stream's terminal event arrives after the submit's outcome", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("hello");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("hi "));
    await screen.findByText(/hi/);

    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));
    server.emit({ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
  });

  it("keeps the one ending, and none in the transcript, when the submit answers before the stream's frames", async () => {
    // A run that finishes at once (the first message of a new session) answers the submit
    // before the just-opened stream has delivered the reply and the terminal event.
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("hello");
    await waitFor(() => expect(server.submits).toHaveLength(1));

    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));
    server.emit(increment("the reply"));
    server.emit({ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    await screen.findByText("the reply");
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(transcript()).toEqual(["user", "assistant"]);
    expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
  });

  it("writes one ending for the last run when two sends both answer before their frames", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("first");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));

    // The second message goes out before the first run's frames have arrived.
    sendPrompt("second");
    await waitFor(() => expect(server.submits).toHaveLength(2));
    server.emit(increment("reply one"));
    server.emit({ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    await screen.findByText("reply one");
    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));
    server.emit(increment("reply two"));
    server.emit({ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    await screen.findByText("reply two");
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(transcript()).toEqual(["user", "assistant", "user", "assistant"]);
    expect(screen.getAllByTestId("run-ending")).toHaveLength(1);
    expect(screen.getByText("reply one").closest("article")).not.toBeNull();
  });

  it("does not end the next run with the previous run's late submit answer", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("first");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("reply one"));
    server.emit({ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } });
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));

    sendPrompt("second");
    await waitFor(() => expect(server.submits).toHaveLength(2));
    await waitFor(() => expect(status()).toHaveTextContent("Running"));
    // The first submit's answer arrives only now.
    server.settleSubmit(runResult("natural-completion", 1));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(status()).toHaveTextContent("Running");
    expect(transcript()).toEqual(["user", "assistant", "user"]);
    expect(screen.queryByTestId("run-ending")).toBeNull();
  });
});

describe("App composer once the conversation has ended (D5)", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  const send = () => screen.getByRole("button", { name: "Send" });
  const attach = () => screen.getByLabelText("attach files");

  it("disables the message box, Send and attach after Stop where nothing is stored, and a new chat enables them again", async () => {
    const server = fakeServer();
    const fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith("/messages")
        ? Promise.resolve(new Response(JSON.stringify({ open: false, running: false, stored: false, items: [] })))
        : server.fetch(input, init)) as typeof globalThis.fetch;
    render(<App client={new ApiClient({ fetch })} />);
    sendPrompt("stream a long answer");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("partial "));
    await screen.findByText(/partial/);
    // Streaming: the composer is the run's, unchanged by this rule.
    expect(attach()).not.toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText(/has ended and cannot take new messages/);

    expect(screen.getByLabelText("prompt")).toBeDisabled();
    expect(send()).toBeDisabled();
    expect(attach()).toBeDisabled();
    const startNew = screen.getByRole("button", { name: "Start a new chat" });
    expect(startNew).toBeEnabled();

    fireEvent.click(startNew);
    expect(screen.getByLabelText("prompt")).toBeEnabled();
    expect(attach()).toBeEnabled();
  });

  it("leaves the composer enabled after a normal completion", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("hello");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("hi "));
    await screen.findByText(/hi/);
    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));

    expect(screen.queryByText(/has ended and cannot take new messages/)).toBeNull();
    expect(screen.getByLabelText("prompt")).toBeEnabled();
    expect(attach()).toBeEnabled();
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "more" } });
    expect(send()).toBeEnabled();
  });
});

/** The transcript's entries in screen order: user, assistant, …; the run's ending is in the activity column. */
function transcript(): string[] {
  return [...screen.getByTestId("messages").children].map(
    (element) => (element as HTMLElement).dataset.kind ?? element.className,
  );
}

describe("App model error ending (N5)", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("explains an error ending and resends the last prompt through the send path", async () => {
    const server = fakeServer();
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("fail now");
    await waitFor(() => expect(server.submits).toEqual(["fail now"]));
    server.emit({ type: "run-terminated", payload: { reason: "unrecoverable-error", turns_taken: 0 } });
    server.settleSubmit(runResult("unrecoverable-error", 0));

    const ending = await screen.findByTestId("run-ending");
    expect(ending).toHaveTextContent("Failed");
    expect(ending).toHaveTextContent("The run stopped because of an error, so the reply is incomplete.");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(server.submits).toEqual(["fail now", "fail now"]));
    // The retried run is under way, so the old ending is gone and no longer offers Retry.
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });
});

describe("App run ending with a cause (ADR 0026)", () => {
  const listed = {
    session_id: "s1",
    label: "Long answer",
    created_at: "2026-12-22T00:00:00Z",
    last_active_at: "2026-12-22T00:00:00Z",
    starred: false,
  };

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("shows a cut reply as limited on the card and in the list, also after the conversation is left", async () => {
    const server = fakeServer({ sessions: [listed] });
    render(<App client={new ApiClient({ fetch: server.fetch })} />);
    sendPrompt("write a long answer");
    await waitFor(() => expect(server.submits).toHaveLength(1));
    server.emit(increment("half of it "));
    await screen.findByText(/half of it/);

    // The submit answers first and knows no cause; the stream's own ending brings it.
    server.settleSubmit(runResult("natural-completion", 1));
    await waitFor(() => expect(status()).toHaveTextContent("Ended"));
    server.emit({ type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1, cause: "output-limit" } });

    await waitFor(() => expect(screen.getByTestId("run-ending")).toHaveAttribute("data-state", "limited"));
    expect(screen.getByTestId("run-ending")).toHaveTextContent("The reply was cut off at the output limit.");
    expect(screen.getByRole("button", { name: "Long answer — Stopped at a limit" })).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]!);
    expect(screen.queryByTestId("run-ending")).toBeNull();
    expect(screen.getByRole("button", { name: "Long answer — Stopped at a limit" })).toBeInTheDocument();
  });
});
