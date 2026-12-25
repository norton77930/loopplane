// Web UI fixes F1/F4/F5: the SPA releases every live session it opened before it
// leaves it, explains a 409 on open and an ended conversation as their own states,
// and names a new conversation from its first message.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ApiError, type ApiClient } from "../api/client";
import type { RawEvent, SessionSummary } from "../api/types";
import { App } from "../App";
import { I18nProvider } from "../i18n/i18n";

const LIVE_KEY = "loopplane.liveSession";

const summary = (over: Partial<SessionSummary> = {}): SessionSummary => ({
  session_id: "old",
  label: "Alpha",
  last_active_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  starred: false,
  model: null,
  ...over,
});

function makeClient(overrides: Record<string, unknown> = {}): ApiClient {
  let opened = 0;
  return {
    openSession: vi.fn(async () => ({ session_id: `s${++opened}` })),
    streamSession: async function* () {
      /* quiet */
    },
    submit: vi.fn(async () => ({})),
    listSessions: async () => [],
    answerApproval: async () => undefined,
    answerQuestion: async () => undefined,
    cancel: vi.fn(async () => undefined),
    // Nothing of what these conversations said is kept, so none is opened again.
    reopenSession: vi.fn(async () => {
      throw new ApiError(404);
    }),
    messages: async () => ({ open: true, running: false, stored: true, items: [] }),
    listModels: async () => [],
    uploadFile: async () => ({ reference: "r", name: "f" }),
    renameSession: vi.fn(async () => undefined),
    deleteSession: vi.fn(async () => undefined),
    starSession: async () => undefined,
    unstarSession: async () => undefined,
    searchSessions: async () => [],
    forkSession: async () => ({ session_id: "fork" }),
    bulkDeleteSessions: async () => ({ deleted: [] }),
    getAgentControls: async () => {
      throw new Error("not needed");
    },
    getSessionCost: async () => {
      throw new Error("not needed");
    },
    getMonthlyCost: async () => {
      throw new Error("not needed");
    },
    ...overrides,
  } as unknown as ApiClient;
}

// The (session id, prompt) pairs submitted; the transport also passes an options slot.
function submitted(client: ApiClient): unknown[][] {
  return (client.submit as unknown as ReturnType<typeof vi.fn>).mock.calls.map(
    ([id, text]) => [id, text],
  );
}

function sendPrompt(text: string) {
  const prompt = screen.getByLabelText(/^(prompt|輸入訊息)$/);
  fireEvent.change(prompt, { target: { value: text } });
  // Submit the form rather than click the labelled button so the helper works in any locale.
  const form = prompt.closest("form");
  if (!form) throw new Error("composer form is missing");
  fireEvent.submit(form);
}

function stubMatchMedia() {
  window.matchMedia = vi.fn().mockReturnValue({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }) as unknown as typeof window.matchMedia;
}

describe("App session release", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    stubMatchMedia();
  });

  it("ends the open session before a new chat opens the next one, keeping its history", async () => {
    const client = makeClient();
    render(<App client={client} />);
    sendPrompt("first");
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "first"]));

    fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]);
    await waitFor(() => expect(client.cancel).toHaveBeenCalledWith("s1"));

    sendPrompt("second");
    await waitFor(() => expect(submitted(client)).toContainEqual(["s2", "second"]));
    expect(client.deleteSession).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ends the open session when another conversation is opened from the sidebar", async () => {
    const client = makeClient({ listSessions: async () => [summary()] });
    render(<App client={client} />);
    sendPrompt("first");
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "first"]));

    fireEvent.click(await screen.findByText("Alpha"));
    await waitFor(() => expect(client.cancel).toHaveBeenCalledWith("s1"));
    expect(client.deleteSession).not.toHaveBeenCalled();
  });

  it("ends the open session when the app is unmounted by logging out", async () => {
    const client = makeClient();
    const view = render(<App client={client} />);
    sendPrompt("first");
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "first"]));

    view.unmount();
    await waitFor(() => expect(client.cancel).toHaveBeenCalledWith("s1"));
  });

  it("ends the session the tab held before a reload, then opens the next one", async () => {
    const first = makeClient();
    const view = render(<App client={first} />);
    sendPrompt("first");
    await waitFor(() => expect(submitted(first)).toContainEqual(["s1", "first"]));
    // A duplicated tab copies sessionStorage while the page is alive: nothing is there yet.
    expect(sessionStorage.getItem(LIVE_KEY)).toBeNull();

    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(sessionStorage.getItem(LIVE_KEY)).toBe("s1");

    let releaseDone!: () => void;
    const order: string[] = [];
    const second = makeClient({
      cancel: vi.fn(
        (id: string) =>
          new Promise<void>((resolve) => {
            order.push(`cancel:${id}`);
            releaseDone = resolve;
          }),
      ),
      openSession: vi.fn(async () => {
        order.push("open");
        return { session_id: "s9" };
      }),
    });
    view.unmount();
    render(<App client={second} />);
    await waitFor(() => expect(second.cancel).toHaveBeenCalledWith("s1"));
    expect(sessionStorage.getItem(LIVE_KEY)).toBeNull();

    sendPrompt("after reload");
    await act(async () => {
      await Promise.resolve();
    });
    expect(second.openSession).not.toHaveBeenCalled();
    releaseDone();
    await waitFor(() => expect(submitted(second)).toContainEqual(["s9", "after reload"]));
    expect(order).toEqual(["cancel:s1", "open"]);
  });

});

describe("App session cost while a run is in flight", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    stubMatchMedia();
  });

  it("requests the session cost when a run starts, before the submit resolves", async () => {
    const getSessionCost = vi.fn(async () => ({ usd_spent: "0.042" }));
    // A run that never settles: the cost must not wait for the submit to resolve.
    const client = makeClient({
      submit: vi.fn(() => new Promise(() => undefined)),
      getSessionCost,
    });
    render(<App client={client} />);
    sendPrompt("first");
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "first"]));
    await waitFor(() => expect(getSessionCost).toHaveBeenCalledWith("s1"));
  });
});

describe("App ended-conversation state (404 on a conversation that is not live)", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    stubMatchMedia();
  });

  it("lets an earlier conversation be written in instead of saying ended or disconnected", async () => {
    const client = makeClient({
      listSessions: async () => [summary()],
      messages: async () => ({
        open: false,
        running: false,
        stored: true,
        items: [{ position: 2, recorded_at: "2026-12-18T01:00:00Z", role: "user", blocks: [{ kind: "text", text: "hi" }] }],
      }),
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByText("Alpha"));

    expect(await screen.findByText(/^Your message goes on in this conversation\./)).toBeInTheDocument();
    expect(screen.queryByText("This conversation has ended and cannot take new messages.")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/Disconnected/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.getByLabelText("prompt")).toBeEnabled();
  });

  it("puts an ended conversation with no messages under the header, with no greeting", async () => {
    const client = makeClient({
      listSessions: async () => [summary()],
      messages: async () => ({ open: false, running: false, stored: true, items: [] }),
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByText("Alpha"));
    await screen.findByText("Nothing was said in this conversation");

    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "thread");
    expect(screen.queryByRole("heading", { name: "Start a conversation" })).toBeNull();
    expect(screen.queryByText("Ask a question, or tell me what you want done.")).toBeNull();

    fireEvent.click(screen.getAllByRole("button", { name: "New conversation" })[0]);
    expect(screen.getByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "empty");
  });

  it("draws everything received when the conversation ends under a streaming reply", async () => {
    const client = makeClient({
      submit: () => new Promise(() => undefined),
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        yield { type: "assistant-output-increment", payload: { text: "| half a row" } } as RawEvent;
        throw new ApiError(404);
      },
    });
    render(<App client={client} />);
    sendPrompt("list them");

    // A row that is still being written is held back.
    await waitFor(() => expect(screen.getByTestId("messages")).toHaveTextContent("| half a row"));
  });

  it("moves text sent into a conversation that is gone to a new chat once", async () => {
    const client = makeClient({
      listSessions: async () => [summary()],
      submit: vi.fn(async (id: string) => {
        if (id === "old") throw new ApiError(404);
        return {};
      }),
    });
    render(<App client={client} />);
    fireEvent.click(await screen.findByText("Alpha"));
    await screen.findByLabelText("prompt");
    sendPrompt("carry me");

    expect(
      await screen.findByText("This conversation has ended and cannot take new messages."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Disconnected/)).toBeNull();
    expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("carry me");
    expect(screen.getByTestId("messages")).not.toHaveTextContent("carry me");

    fireEvent.click(screen.getByRole("button", { name: "Start a new chat" }));
    expect(
      screen.queryByText("This conversation has ended and cannot take new messages."),
    ).toBeNull();
    expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("carry me");

    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "carry me"]));
    expect(client.submit).toHaveBeenCalledTimes(2);
    expect(screen.getAllByText("carry me")).toHaveLength(1);
  });

  it("says a conversation has ended in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <App
          client={makeClient({
            listSessions: async () => [summary()],
            submit: async () => {
              throw new ApiError(404);
            },
          })}
        />
      </I18nProvider>,
    );
    fireEvent.click(await screen.findByText("Alpha"));
    await screen.findByLabelText("輸入訊息");
    sendPrompt("還在嗎");
    expect(await screen.findByText("這段對話已結束，無法再接收新訊息。")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "開始新對話" })).toBeInTheDocument();
    expect(screen.queryByText(/已斷線/)).toBeNull();
  });
});

describe("App busy-session state (409 on open)", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    stubMatchMedia();
  });

  function busyClient() {
    let busy = true;
    const live = "other-tab";
    return makeClient({
      listSessions: async () => [
        summary({ session_id: "done", label: "Done" }),
        summary({ session_id: live, label: "Elsewhere" }),
      ],
      openSession: vi.fn(async () => {
        if (busy) throw new ApiError(409);
        return { session_id: "fresh" };
      }),
      cancel: vi.fn(async (id: string) => {
        if (id !== live) throw new ApiError(404);
        busy = false;
      }),
    });
  }

  it("explains the busy slot, keeps the text once, and ends the other conversation to send it", async () => {
    const client = busyClient();
    render(<App client={client} />);
    sendPrompt("pending words");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Another conversation of yours is still running, so your message was not sent.");
    expect(alert).not.toHaveTextContent("Disconnected");
    expect(document.querySelector(".status")).not.toHaveAttribute("data-status", "error");
    expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("pending words");
    expect(screen.getByTestId("messages")).not.toHaveTextContent("pending words");
    expect(client.submit).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "End it and send" }));
    await waitFor(() => expect(submitted(client)).toContainEqual(["fresh", "pending words"]));
    expect(client.submit).toHaveBeenCalledTimes(1);
    expect(client.cancel).toHaveBeenCalledWith("other-tab");
    expect(client.deleteSession).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("");
    expect(screen.getAllByText("pending words")).toHaveLength(1);
  });

  it("explains the busy slot in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <App client={busyClient()} />
      </I18nProvider>,
    );
    sendPrompt("pending");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("你的另一段對話仍在進行中，這則訊息還沒送出。");
    expect(alert).not.toHaveTextContent("已斷線");
    expect(screen.getByRole("button", { name: "結束它並送出" })).toBeInTheDocument();
  });

  const BUSY = "The server is busy with another conversation. Try again later.";

  it("says plainly when none of the user's conversations can be ended", async () => {
    const client = makeClient({
      listSessions: async () => [summary({ session_id: "done", label: "Done" })],
      openSession: vi.fn(async () => {
        throw new ApiError(409);
      }),
      cancel: vi.fn(async () => {
        throw new ApiError(404);
      }),
    });
    render(<App client={client} />);
    sendPrompt("keep me");
    fireEvent.click(await screen.findByRole("button", { name: "End it and send" }));

    expect(await screen.findByText(BUSY)).toBeInTheDocument();
    expect(client.cancel).toHaveBeenCalledWith("done");
    expect(client.openSession).toHaveBeenCalledTimes(1);
    expect(client.submit).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "End it and send" })).toBeNull();
    expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("keep me");
    expect(screen.getByTestId("messages")).not.toHaveTextContent("keep me");
  });

  it("says plainly when the open still answers 409 after ending a conversation, without looping", async () => {
    const client = makeClient({
      listSessions: async () => [summary({ session_id: "mine", label: "Mine" })],
      openSession: vi.fn(async () => {
        throw new ApiError(409);
      }),
      cancel: vi.fn(async () => undefined),
    });
    render(<App client={client} />);
    sendPrompt("keep me");
    fireEvent.click(await screen.findByRole("button", { name: "End it and send" }));

    expect(await screen.findByText(BUSY)).toBeInTheDocument();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(client.openSession).toHaveBeenCalledTimes(2);
    expect(client.submit).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("keep me");
    expect(screen.getByTestId("messages")).not.toHaveTextContent("keep me");
  });

  it("says the server is busy in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <App
          client={makeClient({
            openSession: vi.fn(async () => {
              throw new ApiError(409);
            }),
            cancel: vi.fn(async () => {
              throw new ApiError(404);
            }),
          })}
        />
      </I18nProvider>,
    );
    sendPrompt("keep");
    fireEvent.click(await screen.findByRole("button", { name: "結束它並送出" }));
    expect(await screen.findByText("伺服器正忙於另一段對話，請稍後再試。")).toBeInTheDocument();
  });
});

describe("App automatic session title", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    stubMatchMedia();
  });

  // Each subscription ends its run so the composer accepts the next message.
  const endsEachRun = {
    streamSession: async function* (): AsyncGenerator<RawEvent> {
      yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } };
    },
  };

  it("names a new conversation from its first message on one capped line", async () => {
    const client = makeClient(endsEachRun);
    render(<App client={client} />);
    sendPrompt("  Summarize what this workspace\ncan do, in three bullet points, and name the two commands a new person runs first.  ");
    await waitFor(() =>
      expect(client.renameSession).toHaveBeenCalledWith(
        "s1",
        "Summarize what this workspace can do, in three bullet points, and name the two c…",
      ),
    );

    sendPrompt("second message");
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "second message"]));
    expect(client.renameSession).toHaveBeenCalledTimes(1);
  });

  it("keeps a short first message whole and never renames a titled conversation", async () => {
    const client = makeClient({ ...endsEachRun, listSessions: async () => [summary()] });
    render(<App client={client} />);
    sendPrompt("hello there");
    await waitFor(() => expect(client.renameSession).toHaveBeenCalledWith("s1", "hello there"));

    fireEvent.click(await screen.findByText("Alpha"));
    await screen.findByLabelText("prompt");
    sendPrompt("more for alpha");
    await waitFor(() => expect(submitted(client)).toContainEqual(["old", "more for alpha"]));
    expect(client.renameSession).toHaveBeenCalledTimes(1);
  });

  it("stays silent when naming the conversation fails", async () => {
    const client = makeClient({
      renameSession: vi.fn(async () => {
        throw new ApiError(500);
      }),
    });
    render(<App client={client} />);
    sendPrompt("hello");
    await waitFor(() => expect(client.renameSession).toHaveBeenCalled());
    await waitFor(() => expect(submitted(client)).toContainEqual(["s1", "hello"]));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
