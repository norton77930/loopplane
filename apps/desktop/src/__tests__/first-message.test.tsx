/**
 * From sending the first message of a conversation to the runtime's first event:
 * the list shows the conversation at once (#109), and a message that was refused
 * leaves nothing behind (#108). The window talks to a fake runtime through the
 * real transport, so opening the conversation can be held or refused as the
 * sidecar would.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

/** A promise settled from outside. */
function gate() {
  let open!: () => void;
  let refuse!: (error: Error) => void;
  const passed = new Promise<void>((resolve, reject) => {
    open = resolve;
    refuse = reject;
  });
  return { passed, open, refuse };
}

type Folder = { id: string; label: string; availability: string; actions: string[] };
const NOTES: Folder = { id: "w1", label: "notes", availability: "available", actions: [] };

function fakeRuntime(
  options: {
    /** Opening a conversation waits for this; a rejection refuses it. */
    open?: (workspaceId?: string) => Promise<void>;
    /** A message waits for this before its first event; a rejection refuses it. */
    submit?: (prompt: string) => Promise<void>;
    folders?: Folder[];
    revalidate?: () => Promise<unknown>;
  } = {},
) {
  const folders = [...(options.folders ?? [])];
  const created: Array<{ workspaceId?: string }> = [];
  const resumed: string[] = [];
  const answered: string[] = [];
  let handler: ((payload: unknown) => void) | null = null;
  let seq = 0;
  const api = {
    app: {
      status: async () => ({ ready: true }),
      shutdown: async () => ({ ok: true }),
      subscribeStatus: () => () => undefined,
    },
    sessions: {
      list: async () => ({ sessions: [] }),
      createInteractive: async (params: { workspaceId?: string }) => {
        created.push({ ...params });
        await options.open?.(params.workspaceId);
        seq += 1;
        return { session_id: `s-${seq}`, subscription_id: `sub-${seq}` };
      },
      resumeInteractive: async (params: { sessionId: string }) => {
        resumed.push(params.sessionId);
        throw new Error("desktop.error.not_found");
      },
      releaseInteractive: async () => ({ released: true }),
    },
    workspaces: {
      list: async () => ({ workspaces: [...folders] }),
      probe: async () => ({ workspaces: [] }),
      revalidate: options.revalidate ?? (async () => ({})),
      chooseAndBind: async () => {
        folders.push(NOTES);
        return { workspace: NOTES };
      },
    },
    interaction: {
      submit: async (_subscriptionId: string, input: { prompt: string }) => {
        await options.submit?.(input.prompt);
        answered.push(input.prompt);
        handler?.({
          method: "runtime.event",
          params: { event: { type: "assistant-output-increment", payload: { text: "Sure.", turn_index: 0 } } },
        });
        return { accepted: true, termination_reason: "natural-completion", turns_taken: 1 };
      },
      cancel: async () => ({}),
      subscribe: (_subscriptionId: string, next: (payload: unknown) => void) => {
        handler = next;
        return () => {
          handler = null;
        };
      },
    },
  };
  return { transport: new SidecarTransport(api as unknown as DesktopApi), created, resumed, answered };
}

function app(transport: SidecarTransport) {
  return (
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>
  );
}

async function send(text: string) {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
  });
}

const list = () => screen.getByTestId("session-list");
const rows = () => list().querySelectorAll(".conversation-row");

/** How many conversations the list held after every change to it. */
function watchRows() {
  const counts: number[] = [];
  const observer = new MutationObserver(() => counts.push(rows().length));
  observer.observe(list(), { childList: true, subtree: true });
  return { counts, stop: () => observer.disconnect() };
}

afterEach(() => {
  localStorage.clear();
  delete (window as unknown as { loopplaneDesktop?: unknown }).loopplaneDesktop;
});

describe("the list between sending the first message and its first event (#109)", () => {
  it("shows the conversation as soon as it is sent, and the real one takes its place", async () => {
    const opening = gate();
    const runtime = fakeRuntime({ open: () => opening.passed });
    render(app(runtime.transport));
    expect(await screen.findByText("No conversations yet")).toBeInTheDocument();

    await send("hello");

    expect(screen.queryByText("No conversations yet")).toBeNull();
    expect(within(list()).getByText("Today")).toBeInTheDocument();
    expect(rows()).toHaveLength(1);
    expect(within(list()).getByText("New conversation").closest("[aria-current]")).toHaveAttribute("aria-current", "true");
    expect(within(list()).getByText("Replying…")).toBeInTheDocument();
    // It has no id yet, so nothing can be done with it and nothing is noted about it.
    expect(within(list()).queryAllByRole("button")).toEqual([]);
    expect(localStorage.getItem("loopplane-conversation-notes")).toBeNull();

    const watch = watchRows();
    await act(async () => opening.open());
    await screen.findByText("Sure.");
    await within(list()).findByText("Completed");
    watch.stop();

    expect(watch.counts.length).toBeGreaterThan(0);
    expect(new Set(watch.counts)).toEqual(new Set([1]));
    expect(within(list()).getByRole("button", { name: /New conversation/ })).toHaveAttribute("aria-current", "true");
    expect(Object.keys(JSON.parse(localStorage.getItem("loopplane-conversation-notes")!))).toEqual(["s-1"]);
  });

  it("drops the row when the message is refused, and a runtime starting later does not bring it back", async () => {
    const opening = gate();
    const runtime = fakeRuntime({ open: () => opening.passed });
    const view = render(app(runtime.transport));
    await send("hello");
    expect(rows()).toHaveLength(1);

    await act(async () => opening.refuse(new Error("desktop.error.unavailable")));

    expect(await screen.findByText("No conversations yet")).toBeInTheDocument();
    expect(screen.getByText("hello")).toBeInTheDocument();

    const starting = fakeRuntime().transport;
    starting.status = async () => ({ ready: false });
    view.rerender(app(starting));
    await waitFor(() => expect(screen.getByTestId("runtime-status")).toHaveTextContent("Starting…"));
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(rows()).toHaveLength(0);
  });

  it("drops the row when the runtime is lost", async () => {
    let emit: (event: unknown) => void = () => undefined;
    (window as unknown as { loopplaneDesktop: unknown }).loopplaneDesktop = {
      app: {
        subscribeStatus: (next: (event: unknown) => void) => {
          emit = next;
          return () => undefined;
        },
      },
    };
    const runtime = fakeRuntime({ open: () => new Promise(() => undefined) });
    render(app(runtime.transport));
    await send("hello");
    expect(rows()).toHaveLength(1);

    act(() => emit({ method: "runtime.state", params: { state: "failed", recovery: "restart_runtime" } }));
    expect(rows()).toHaveLength(0);
    act(() => emit({ method: "runtime.state", params: { state: "ready" } }));
    expect(rows()).toHaveLength(0);
  });

  it("drops the row when a stopped message ends without an event", async () => {
    const answering = gate();
    const runtime = fakeRuntime({ submit: () => answering.passed });
    render(app(runtime.transport));
    await send("hello");
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    // Still being stopped: a first event may yet arrive, so the row does not blink.
    expect(rows()).toHaveLength(1);

    await act(async () => answering.refuse(new Error("desktop.error.cancelled")));

    await waitFor(() => expect(rows()).toHaveLength(0));
  });

  it("drops the row when the message ends without an event or an error", async () => {
    const answering = gate();
    const runtime = fakeRuntime();
    runtime.transport.run = async function* () {
      await answering.passed;
    };
    render(app(runtime.transport));
    await send("hello");
    expect(rows()).toHaveLength(1);

    await act(async () => answering.open());

    expect(rows()).toHaveLength(0);
  });

  it("has no row after New conversation", async () => {
    const runtime = fakeRuntime({ submit: () => Promise.reject(new Error("desktop.error.unavailable")) });
    render(app(runtime.transport));
    await send("hello");

    await act(async () => {
      fireEvent.click(screen.getByLabelText("LoopPlane smoke new session"));
    });

    expect(rows()).toHaveLength(0);
    expect(screen.getByText("No conversations yet")).toBeInTheDocument();
  });

  it("keeps the one row while the message is sent again without a folder that is gone", async () => {
    const second = gate();
    const runtime = fakeRuntime({
      folders: [NOTES],
      open: (workspaceId) =>
        workspaceId ? Promise.reject(new Error("desktop.error.not_found")) : second.passed,
      revalidate: () => Promise.reject(new Error("desktop.error.not_found")),
    });
    render(app(runtime.transport));
    await screen.findAllByText("notes");
    const watch = watchRows();

    await send("hello");
    await waitFor(() => expect(runtime.created).toHaveLength(2));
    expect(rows()).toHaveLength(1);
    await act(async () => second.open());
    await screen.findByText("Sure.");
    watch.stop();

    expect(new Set(watch.counts)).toEqual(new Set([1]));
  });
});

describe("a first message that was refused (#108)", () => {
  it("opens a new conversation for the next message, with the folder bound since, and resumes nothing", async () => {
    const runtime = fakeRuntime({
      submit: (prompt) =>
        prompt === "hello" ? Promise.reject(new Error("desktop.error.unavailable")) : Promise.resolve(),
    });
    render(app(runtime.transport));
    await send("hello");
    expect(await screen.findByText("No conversations yet")).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Bind a folder…/ }));
    });
    await screen.findAllByText("notes");
    await send("again");
    await screen.findByText("Sure.");

    expect(runtime.created).toEqual([{ workspaceId: undefined }, { workspaceId: "w1" }]);
    expect(runtime.resumed).toEqual([]);
    expect(runtime.answered).toEqual(["again"]);
    expect(within(list()).getAllByRole("button", { name: /New conversation/ })).toHaveLength(1);
  });
});
