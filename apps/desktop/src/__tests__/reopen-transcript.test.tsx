/**
 * A past conversation shows what was said when it is selected (#20), in the
 * runtime that ran it and after a relaunch. The window reads it through the
 * real transport: the runtime serves the history of a conversation it has open,
 * so the window opens the conversation before it reads the history.
 */

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

type Said = Array<{ role: string; text: string }>;

const PAST: Record<string, Said> = {
  "s-old": [
    { role: "user", text: "What is in the notes?" },
    { role: "assistant", text: "" },
    { role: "user", text: "" },
    { role: "assistant", text: "The notes list three errands." },
  ],
  "s-other": [
    { role: "user", text: "Another question" },
    { role: "assistant", text: "Another answer" },
  ],
};

/** The parts of the desktop API the window uses here, answering as the sidecar does. */
function fakeRuntime(options: { holdResume?: (sessionId: string) => Promise<void> } = {}) {
  const open = new Set<string>();
  const opened: Array<{ sessionId?: string; workspaceId?: string }> = [];
  const submitted: Array<{ subscriptionId: string; prompt: string }> = [];
  const subscriptions = new Map<string, string>();
  let handler: ((payload: unknown) => void) | null = null;
  let seq = 0;
  const api = {
    app: {
      status: async () => ({ ready: true }),
      shutdown: async () => ({ ok: true }),
      subscribeStatus: () => () => undefined,
    },
    sessions: {
      list: async () => ({
        sessions: [
          { session_id: "s-old", title: "Errands", starred: false },
          { session_id: "s-other", title: "Other talk", starred: false },
        ],
      }),
      history: async (sessionId: string) => {
        // As `session.history`: only a conversation open in this runtime has one.
        if (!open.has(sessionId)) throw new Error("desktop.error.not_found");
        return { session_id: sessionId, entries: PAST[sessionId] ?? [] };
      },
      rename: async () => ({}),
      setStarred: async () => ({}),
      delete: async () => ({}),
      fork: async () => ({}),
      createInteractive: async (params: { workspaceId?: string }) => {
        opened.push({ ...params });
        const subscription = `sub-${++seq}`;
        subscriptions.set(subscription, "s-new");
        open.add("s-new");
        return { session_id: "s-new", subscription_id: subscription };
      },
      resumeInteractive: async (params: { sessionId: string; workspaceId?: string }) => {
        opened.push({ ...params });
        await options.holdResume?.(params.sessionId);
        const subscription = `sub-${++seq}`;
        subscriptions.set(subscription, params.sessionId);
        open.add(params.sessionId);
        return { session_id: params.sessionId, subscription_id: subscription };
      },
      releaseInteractive: async () => ({ released: true }),
    },
    projects: { list: async () => ({ projects: [] }) },
    workspaces: {
      list: async () => ({ workspaces: [] }),
      probe: async () => ({ workspaces: [] }),
      revalidate: async () => ({}),
    },
    interaction: {
      submit: async (subscriptionId: string, input: { prompt: string }) => {
        submitted.push({ subscriptionId, prompt: input.prompt });
        handler?.({
          method: "runtime.event",
          params: { event: { type: "assistant-output-increment", payload: { text: "Sure.", turn_index: 0 } } },
        });
        return {
          accepted: true,
          subscription_id: subscriptionId,
          session_id: subscriptions.get(subscriptionId),
          termination_reason: "natural-completion",
          turns_taken: 1,
        };
      },
      cancel: async () => ({}),
      answerApproval: async () => ({}),
      answerQuestion: async () => ({}),
      subscribe: (_subscriptionId: string, next: (payload: unknown) => void) => {
        handler = next;
        return () => {
          handler = null;
        };
      },
    },
  };
  return {
    transport: new SidecarTransport(api as unknown as DesktopApi),
    opened,
    submitted,
    sessionOf: (subscriptionId: string) => subscriptions.get(subscriptionId),
  };
}

function renderApp(transport: SidecarTransport) {
  return render(
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>,
  );
}

async function select(title: RegExp) {
  fireEvent.click(await screen.findByRole("button", { name: title }));
}

describe("a reopened conversation shows its transcript (#20)", () => {
  afterEach(() => {
    localStorage.clear();
  });

  it("shows what the person and the assistant said, not the empty view", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);

    await select(/Errands/);

    expect(await screen.findByText("What is in the notes?")).toBeInTheDocument();
    expect(screen.getByText("The notes list three errands.")).toBeInTheDocument();
    expect(screen.queryByText("Start a conversation")).toBeNull();
    expect(runtime.opened).toEqual([{ sessionId: "s-old", workspaceId: undefined }]);
  });

  it("adds the next message to the same conversation, below what was said before", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);
    await select(/Errands/);
    await screen.findByText("The notes list three errands.");

    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "And the fourth?" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));

    expect(await screen.findByText("Sure.")).toBeInTheDocument();
    expect(runtime.submitted).toHaveLength(1);
    expect(runtime.sessionOf(runtime.submitted[0]!.subscriptionId)).toBe("s-old");
    expect(screen.getByText("What is in the notes?")).toBeInTheDocument();
  });

  it("never sends to the conversation left while it was still opening", async () => {
    let letGo!: () => void;
    const held = new Promise<void>((resolve) => {
      letGo = resolve;
    });
    const runtime = fakeRuntime({
      holdResume: (sessionId) => (sessionId === "s-old" ? held : Promise.resolve()),
    });
    renderApp(runtime.transport);

    await select(/Errands/);
    await select(/Other talk/);
    await act(async () => letGo());

    expect(await screen.findByText("Another answer")).toBeInTheDocument();
    expect(screen.queryByText("The notes list three errands.")).toBeNull();

    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "next" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    await waitFor(() => expect(runtime.submitted).toHaveLength(1));
    expect(runtime.sessionOf(runtime.submitted[0]!.subscriptionId)).toBe("s-other");
  });
});
