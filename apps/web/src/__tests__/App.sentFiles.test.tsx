// The files that went with a message are named on it, and are in one place only: on the
// message once it is shown, or back in the composer when it did not go.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError, type ApiClient } from "../api/client";
import { App } from "../App";

function makeClient(overrides: Record<string, unknown> = {}): ApiClient {
  return {
    openSession: vi.fn(async () => ({ session_id: "s1" })),
    streamSession: async function* () {
      /* quiet */
    },
    submit: vi.fn(async () => ({})),
    listSessions: async () => [],
    answerApproval: async () => undefined,
    answerQuestion: async () => undefined,
    cancel: vi.fn(async () => undefined),
    messages: async () => ({ open: true, running: false, stored: true, items: [] }),
    listModels: async () => [],
    uploadFile: async (file: File) => {
      if (file.name.startsWith("bad")) throw new ApiError(415);
      return { reference: `upload://${file.name}`, name: file.name };
    },
    renameSession: async () => undefined,
    getAgentControls: async () => ({ actions: [] }),
    getSessionCost: async () => {
      throw new Error("not needed");
    },
    getMonthlyCost: async () => {
      throw new Error("not needed");
    },
    ...overrides,
  } as unknown as ApiClient;
}

/** A submit that answers when the test says so. */
function held() {
  let accept!: () => void;
  let refuse!: (error: unknown) => void;
  const submit = vi.fn(
    () =>
      new Promise((resolve, reject) => {
        accept = () => resolve({});
        refuse = reject;
      }),
  );
  return {
    submit,
    accept: () => act(async () => accept()),
    refuse: (error: unknown) => act(async () => refuse(error)),
  };
}

/** An answer the test gives itself, without a render of its own as `held` does. */
function pending<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((done, failed) => {
    resolve = done;
    reject = failed;
  });
  return { promise, resolve, reject };
}

const prompt = () => screen.getByLabelText("prompt");
const inComposer = () => [...document.querySelectorAll(".attachment-name")].map((name) => name.textContent);
/** The names on the message in the transcript; none when it says nothing of files. */
const onMessage = () => {
  const list = screen.queryByRole("list", { name: "Attached files" });
  return list ? within(list).getAllByRole("listitem").map((item) => item.textContent) : [];
};

/** Choose `names` in the file picker; images need no leave from the host. */
function pick(...names: string[]) {
  const files = names.map((name) => new File(["x"], name, { type: name.endsWith(".txt") ? "text/plain" : "image/png" }));
  fireEvent.change(screen.getByLabelText("attach files"), { target: { files } });
}

/** Attach `names` and wait until each is done or failed. */
async function attach(...names: string[]) {
  await act(async () => pick(...names));
  await waitFor(() => expect(screen.queryByText("uploading")).toBeNull());
}

function send(text: string) {
  fireEvent.change(prompt(), { target: { value: text } });
  fireEvent.submit(prompt().closest("form") as HTMLFormElement);
}

describe("App files on a sent message", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("leaves the composer for the message as soon as the message appears", async () => {
    const run = held();
    render(<App client={makeClient({ submit: run.submit })} />);
    await attach("b.png", "bad.png", "a.png");

    send("look");

    // Only what was sent, in the composer's order; the failed one stays where it was.
    expect(onMessage()).toEqual(["b.png", "a.png"]);
    expect(inComposer()).toEqual(["bad.png"]);
    await waitFor(() =>
      expect(run.submit).toHaveBeenCalledWith("s1", "look", {
        uploads: [{ reference: "upload://b.png" }, { reference: "upload://a.png" }],
      }),
    );
    expect(JSON.stringify([localStorage, sessionStorage])).not.toContain(".png");
  });

  it("keeps what was attached while the run was going", async () => {
    const run = held();
    render(<App client={makeClient({ submit: run.submit })} />);
    await attach("a.png");
    send("look");
    await waitFor(() => expect(run.submit).toHaveBeenCalled());
    await attach("later.png");

    await run.accept();

    expect(inComposer()).toEqual(["later.png"]);
    expect(onMessage()).toEqual(["a.png"]);
  });

  it("comes back once, ahead of newer files, when the send fails", async () => {
    const run = held();
    render(<App client={makeClient({ submit: run.submit })} />);
    await attach("a.png", "b.png");
    send("look");
    expect(onMessage()).toEqual(["a.png", "b.png"]);
    expect(inComposer()).toEqual([]);
    await waitFor(() => expect(run.submit).toHaveBeenCalled());
    await attach("later.png");

    await run.refuse(new Error("offline"));

    expect(inComposer()).toEqual(["a.png", "b.png", "later.png"]);
    expect(onMessage()).toEqual([]);
    expect(prompt()).toHaveValue("look");
  });

  it("comes back also when a newer file finishes uploading at that very moment", async () => {
    const run = pending<unknown>();
    const upload = pending<{ reference: string; name: string }>();
    const submit = vi.fn(() => run.promise);
    render(
      <App
        client={makeClient({
          submit,
          uploadFile: async (file: File) =>
            file.name === "later.png" ? upload.promise : { reference: `upload://${file.name}`, name: file.name },
        })}
      />,
    );
    await attach("a.png");
    send("look");
    await waitFor(() => expect(submit).toHaveBeenCalled());
    pick("later.png");
    expect(await screen.findByText("uploading")).toBeInTheDocument();

    // Both answers arrive before the page is drawn again.
    await act(async () => {
      run.reject(new Error("offline"));
      upload.resolve({ reference: "upload://later.png", name: "later.png" });
    });

    expect(inComposer()).toEqual(["a.png", "later.png"]);
    expect(screen.queryByText("uploading")).toBeNull();
    expect(onMessage()).toEqual([]);
  });

  it("does not come back when a newer file finishes uploading as the message goes", async () => {
    const upload = pending<{ reference: string; name: string }>();
    const ended = pending<void>();
    let busy = true;
    const client = makeClient({
      openSession: async () => {
        if (busy) throw new ApiError(409);
        return { session_id: "fresh" };
      },
      listSessions: async () => [
        { session_id: "other", label: "Elsewhere", last_active_at: "2026-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
      ],
      cancel: () => {
        busy = false;
        return ended.promise;
      },
      uploadFile: async (file: File) =>
        file.name === "later.png" ? upload.promise : { reference: `upload://${file.name}`, name: file.name },
    });
    render(<App client={client} />);
    await attach("a.png");
    send("look");
    fireEvent.click(await screen.findByRole("button", { name: "End it and send" }));
    pick("later.png");
    expect(await screen.findByText("uploading")).toBeInTheDocument();

    await act(async () => {
      ended.resolve();
      upload.resolve({ reference: "upload://later.png", name: "later.png" });
    });

    await waitFor(() => expect(client.submit).toHaveBeenCalled());
    expect(onMessage()).toEqual(["a.png"]);
    expect(inComposer()).toEqual(["later.png"]);
  });

  it("comes back once when another conversation was opened before the send failed", async () => {
    const run = held();
    const client = makeClient({
      submit: run.submit,
      listSessions: async () => [
        { session_id: "other", label: "Elsewhere", last_active_at: "2026-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
      ],
    });
    render(<App client={client} />);
    await attach("a.png");
    send("look");
    await waitFor(() => expect(run.submit).toHaveBeenCalled());
    fireEvent.click((await screen.findByText("Elsewhere")).closest("button") as HTMLButtonElement);
    await waitFor(() => expect(onMessage()).toEqual([]));
    expect(inComposer()).toEqual([]);

    await run.refuse(new Error("offline"));

    expect(inComposer()).toEqual(["a.png"]);
    expect(onMessage()).toEqual([]);
  });

  it("comes back when the conversation has ended", async () => {
    const run = held();
    render(<App client={makeClient({ submit: run.submit })} />);
    await attach("a.png");
    send("look");
    expect(inComposer()).toEqual([]);
    await waitFor(() => expect(run.submit).toHaveBeenCalled());

    await run.refuse(new ApiError(404));

    expect(inComposer()).toEqual(["a.png"]);
    expect(onMessage()).toEqual([]);
  });

  it("comes back when the conversation cannot be opened", async () => {
    const client = makeClient({
      openSession: async () => {
        throw new Error("offline");
      },
    });
    render(<App client={client} />);
    await attach("a.png");

    send("look");
    expect(inComposer()).toEqual([]);
    await screen.findByRole("alert");

    expect(inComposer()).toEqual(["a.png"]);
    expect(onMessage()).toEqual([]);
  });

  it("comes back when the host gives no leave to attach it", async () => {
    const client = makeClient();
    render(<App client={client} />);
    await attach("notes.txt");

    send("look");
    expect(inComposer()).toEqual([]);
    await screen.findByRole("alert");

    expect(inComposer()).toEqual(["notes.txt"]);
    expect(onMessage()).toEqual([]);
    expect(client.submit).not.toHaveBeenCalled();
  });

  it("comes back on a busy server, and goes with 'End it and send'", async () => {
    let busy = true;
    const client = makeClient({
      listSessions: async () => [
        { session_id: "other", label: "Elsewhere", last_active_at: "2026-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
      ],
      openSession: async () => {
        if (busy) throw new ApiError(409);
        return { session_id: "fresh" };
      },
      cancel: async () => {
        busy = false;
      },
    });
    render(<App client={client} />);
    await attach("a.png");
    send("look");
    const end = await screen.findByRole("button", { name: "End it and send" });
    expect(inComposer()).toEqual(["a.png"]);
    expect(onMessage()).toEqual([]);

    fireEvent.click(end);

    await waitFor(() =>
      expect(client.submit).toHaveBeenCalledWith("fresh", "look", { uploads: [{ reference: "upload://a.png" }] }),
    );
    expect(onMessage()).toEqual(["a.png"]);
    expect(inComposer()).toEqual([]);
  });
});
