/**
 * A past conversation shows what was said when it is selected (#20), in the
 * runtime that ran it and after a relaunch. The window reads it through the
 * real transport: the runtime serves the history of a conversation it has open,
 * so the window opens the conversation before it reads the history.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

type Said = Array<{ role: string; text: string }>;

const LONG = "x".repeat(4096);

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
  "s-refused": [{ role: "user", text: "Sum up the notes" }],
  "s-long": [{ role: "user", text: LONG }],
};

/** How the last run ended, where it is recorded. */
const ENDED: Record<string, string> = {
  "s-old": "natural-completion",
  "s-refused": "unrecoverable-error",
  "s-long": "unrecoverable-error",
};

/** The parts of the desktop API the window uses here, answering as the sidecar does. */
function fakeRuntime(
  options: {
    holdResume?: (sessionId: string) => Promise<void>;
    folder?: boolean;
    unreadable?: string;
  } = {},
) {
  const open = new Set<string>();
  const opened: Array<{ sessionId?: string; workspaceId?: string }> = [];
  const released: string[] = [];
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
          { session_id: "s-refused", title: "Refused talk", starred: false },
          { session_id: "s-long", title: "Long talk", starred: false },
          // Listed, but the runtime can no longer open it.
          { session_id: "s-gone", title: "Lost chat", starred: false },
        ],
      }),
      history: async (sessionId: string) => {
        // As `session.history`: only a conversation open in this runtime has one.
        if (!open.has(sessionId) || sessionId === options.unreadable) {
          throw new Error("desktop.error.not_found");
        }
        return { session_id: sessionId, entries: PAST[sessionId] ?? [], last_run_ended: ENDED[sessionId] ?? null };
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
        if (params.sessionId === "s-gone") throw new Error("desktop.error.not_found");
        await options.holdResume?.(params.sessionId);
        const subscription = `sub-${++seq}`;
        subscriptions.set(subscription, params.sessionId);
        open.add(params.sessionId);
        return { session_id: params.sessionId, subscription_id: subscription };
      },
      releaseInteractive: async (subscriptionId: string) => {
        released.push(subscriptionId);
        return { released: true };
      },
    },
    projects: { list: async () => ({ projects: [] }) },
    workspaces: {
      list: async () => ({
        workspaces: options.folder
          ? [{ id: "w1", label: "notes", availability: "available", actions: [] }]
          : [],
      }),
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
    released,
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

function submit(text: string) {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
}

/** A resume that waits until `letGo` is called. */
function heldOpen() {
  let letGo!: () => void;
  const held = new Promise<void>((resolve) => {
    letGo = resolve;
  });
  return { held, letGo };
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

  it("says that the last run failed, and sends its message again once (#81)", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);
    await select(/Refused talk/);
    const line = (await screen.findByText(/before a reply was written/)).closest(".run-ended") as HTMLElement;

    fireEvent.click(within(line).getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(runtime.submitted.map(({ prompt }) => prompt)).toEqual(["Sum up the notes"]));
    expect(runtime.sessionOf(runtime.submitted[0]!.subscriptionId)).toBe("s-refused");
    await screen.findByText("Sure.");
    expect(document.querySelector(".run-ended button")).toBeNull();
  });

  it("offers no retry for a message it may hold only a part of (#81)", async () => {
    renderApp(fakeRuntime().transport);
    await select(/Long talk/);

    const line = (await screen.findByText(/before a reply was written/)).closest(".run-ended") as HTMLElement;
    expect(within(line).queryByRole("button")).toBeNull();
  });

  it("adds no line under a conversation whose last run ended well (#81)", async () => {
    renderApp(fakeRuntime().transport);
    await select(/Errands/);
    await screen.findByText("The notes list three errands.");

    expect(document.querySelector(".run-ended")).toBeNull();
  });

  it("does not take a message while a conversation opens, and sends the next one to it once (#20)", async () => {
    const { held, letGo } = heldOpen();
    const runtime = fakeRuntime({ holdResume: () => held });
    renderApp(runtime.transport);

    await select(/Errands/);
    expect(screen.getByLabelText("LoopPlane smoke prompt")).toBeDisabled();
    expect(screen.getByRole("button", { name: "LoopPlane smoke submit" })).toBeDisabled();
    submit("one");
    submit("two");
    await act(async () => letGo());
    await screen.findByText("The notes list three errands.");
    expect(runtime.submitted).toEqual([]);

    submit("three");
    await screen.findByText("Sure.");
    expect(runtime.submitted.map((sent) => sent.prompt)).toEqual(["three"]);
    expect(runtime.sessionOf(runtime.submitted[0]!.subscriptionId)).toBe("s-old");
  });

  it("does not open another conversation while one is still opening (#20)", async () => {
    const { held, letGo } = heldOpen();
    const runtime = fakeRuntime({
      holdResume: (sessionId) => (sessionId === "s-old" ? held : Promise.resolve()),
    });
    renderApp(runtime.transport);

    await select(/Errands/);
    // Not `disabled`: that would drop the keyboard focus from the row just clicked (#108).
    const errands = screen.getByRole("button", { name: /Errands/ });
    const other = screen.getByRole("button", { name: /Other talk/ });
    for (const row of [errands, other]) {
      expect(row).toHaveAttribute("aria-disabled", "true");
      expect(row).toBeEnabled();
    }
    errands.focus();
    fireEvent.click(other);
    await act(async () => letGo());
    await screen.findByText("The notes list three errands.");
    expect(runtime.opened.map((open) => open.sessionId)).toEqual(["s-old"]);
    expect(errands).toHaveFocus();
    expect(errands).not.toHaveAttribute("aria-disabled");

    await select(/Other talk/);
    expect(await screen.findByText("Another answer")).toBeInTheDocument();
    expect(screen.queryByText("The notes list three errands.")).toBeNull();
    submit("next");
    await waitFor(() => expect(runtime.submitted).toHaveLength(1));
    expect(runtime.sessionOf(runtime.submitted[0]!.subscriptionId)).toBe("s-other");
  });

  it("opens two conversations clicked in one tick one after the other, and shows the last (#108)", async () => {
    const { held, letGo } = heldOpen();
    const runtime = fakeRuntime({
      holdResume: (sessionId) => (sessionId === "s-old" ? held : Promise.resolve()),
    });
    renderApp(runtime.transport);
    const errands = await screen.findByRole("button", { name: /Errands/ });
    const other = screen.getByRole("button", { name: /Other talk/ });

    // One act, so the rows are not drawn as busy between the two clicks.
    await act(async () => {
      errands.click();
      other.click();
    });
    expect(runtime.opened.map((open) => open.sessionId)).toEqual(["s-old"]);

    await act(async () => letGo());
    expect(await screen.findByText("Another answer")).toBeInTheDocument();
    expect(runtime.opened.map((open) => open.sessionId)).toEqual(["s-old", "s-other"]);
    expect(runtime.released).toEqual(["sub-1", "sub-2"]);
    expect(screen.queryByText("The notes list three errands.")).toBeNull();
    expect(other).toHaveAttribute("aria-current", "true");
  });

  it("keeps the text when a conversation starts to open in the tick it is sent in (#108)", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);
    const errands = await screen.findByRole("button", { name: /Errands/ });
    const prompt = screen.getByLabelText("LoopPlane smoke prompt");
    fireEvent.change(prompt, { target: { value: "keep me" } });

    await act(async () => {
      errands.click();
      screen.getByRole("button", { name: "LoopPlane smoke submit" }).click();
    });
    await screen.findByText("The notes list three errands.");

    expect(runtime.submitted).toEqual([]);
    expect(prompt).toHaveValue("keep me");
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    expect(prompt).toHaveValue("");
    await screen.findByText("Sure.");
    expect(runtime.submitted.map((sent) => sent.prompt)).toEqual(["keep me"]);
  });

  it("keeps the text when another run starts in the tick it is sent in (#108)", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);
    await screen.findByRole("button", { name: /Errands/ });
    submit("first");
    await screen.findByText("Sure.");
    const regenerate = await screen.findByRole("button", { name: "Regenerate" });
    const prompt = screen.getByLabelText("LoopPlane smoke prompt");
    fireEvent.change(prompt, { target: { value: "keep me" } });

    await act(async () => {
      regenerate.click();
      screen.getByRole("button", { name: "LoopPlane smoke submit" }).click();
    });
    await waitFor(() => expect(runtime.submitted).toHaveLength(2));

    expect(runtime.submitted.map((sent) => sent.prompt)).toEqual(["first", "first"]);
    expect(prompt).toHaveValue("keep me");
  });

  it("lets go of a past conversation once it is shown, so the profile is not busy (#20)", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);

    await select(/Errands/);
    await screen.findByText("The notes list three errands.");

    await waitFor(() => expect(runtime.released).toEqual(["sub-1"]));
  });

  it("opens a shown conversation with the bound folder when the next message is sent (#20, #87)", async () => {
    const runtime = fakeRuntime({ folder: true });
    renderApp(runtime.transport);
    await screen.findAllByText("notes");

    await select(/Errands/);
    await screen.findByText("The notes list three errands.");
    submit("Read the notes");
    await screen.findByText("Sure.");

    expect(runtime.opened).toEqual([
      { sessionId: "s-old", workspaceId: undefined },
      { sessionId: "s-old", workspaceId: "w1" },
    ]);
    expect(runtime.submitted).toHaveLength(1);
    expect(runtime.submitted[0]!.subscriptionId).toBe("sub-2");
    expect(runtime.sessionOf("sub-2")).toBe("s-old");
  });

  it("says when a conversation cannot be opened and leaves it unselected (#20)", async () => {
    const runtime = fakeRuntime();
    renderApp(runtime.transport);

    await select(/Lost chat/);

    expect(await screen.findByTestId("conversation-open-failed")).toHaveTextContent(
      "This conversation could not be opened.",
    );
    for (const row of screen.getAllByRole("button", { name: /Lost chat/ })) {
      expect(row).not.toHaveAttribute("aria-current");
    }
    submit("hello");
    await screen.findByText("Sure.");
    expect(runtime.opened.at(-1)).toEqual({ workspaceId: undefined });
  });

  it("says when what was said in a conversation cannot be shown, and keeps it selected (#20)", async () => {
    const runtime = fakeRuntime({ unreadable: "s-old" });
    renderApp(runtime.transport);

    await select(/Errands/);

    expect(await screen.findByTestId("conversation-read-failed")).toHaveTextContent(
      "Earlier messages in this conversation could not be shown.",
    );
    submit("go on");
    await screen.findByText("Sure.");
    expect(runtime.sessionOf(runtime.submitted[0]!.subscriptionId)).toBe("s-old");
    expect(screen.queryByTestId("conversation-read-failed")).toBeNull();
  });
});
