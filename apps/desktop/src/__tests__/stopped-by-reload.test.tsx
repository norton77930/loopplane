/**
 * The window was reloaded while a run was going on: the new page opens that conversation and says
 * at its end that the run stopped (#180).
 */

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";

import { App } from "../App";
import type { LoopPlaneDesktopApi } from "../global";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

const TITLES: Record<string, string> = { "s-stopped": "Install steps", "s-other": "Other talk" };
const LINES = {
  "file-change": "The change waiting for approval was not made. Everything before it is kept. Send a message to carry on.",
  action: "The action waiting for approval was not taken. Everything before it is kept. Send a message to carry on.",
  none: "Everything before it is kept. Send a message to carry on.",
};

/** The runtime behind a page that starts; `take` is what main answers about the reload. */
function startPage(take?: () => Promise<unknown>, more: object = {}) {
  const opened: string[] = [];
  const subscriptions = new Map<string, string>();
  let status: ((event: unknown) => void) | null = null;
  let push: ((payload: unknown) => void) | null = null;
  const open = async (session: string) => {
    const subscription_id = `sub-${subscriptions.size + 1}`;
    subscriptions.set(subscription_id, session);
    return { session_id: session, subscription_id };
  };
  const api = {
    app: {
      status: async () => ({ ready: true }),
      subscribeStatus: (next: (event: unknown) => void) => {
        status = next;
        return () => undefined;
      },
    },
    sessions: {
      list: async () => ({
        sessions: Object.entries(TITLES).map(([session_id, title]) => ({ session_id, title, starred: false })),
      }),
      history: async (sessionId: string) => ({
        session_id: sessionId,
        entries: [
          { role: "user", text: `Asked in ${sessionId}` },
          { role: "assistant", text: `Answered in ${sessionId}` },
        ],
      }),
      createInteractive: () => open("s-new"),
      resumeInteractive: ({ sessionId }: { sessionId: string }) => {
        opened.push(sessionId);
        return open(sessionId);
      },
      releaseInteractive: async () => ({ released: true }),
      ...(take ? { takeStoppedByReload: take } : {}),
    },
    projects: { list: async () => ({ projects: [] }) },
    workspaces: { list: async () => ({ workspaces: [] }), probe: async () => ({ workspaces: [] }) },
    command: { execute: async () => ({ text: "No cost yet." }) },
    interaction: {
      submit: async (subscription_id: string) => {
        push?.({
          method: "runtime.event",
          params: { event: { type: "assistant-output-increment", payload: { text: "Sure.", turn_index: 0 } } },
        });
        return { accepted: true, subscription_id, session_id: subscriptions.get(subscription_id), termination_reason: "natural-completion", turns_taken: 1 };
      },
      subscribe: (_id: string, next: (payload: unknown) => void) => {
        push = next;
        return () => undefined;
      },
    },
  };
  window.loopplaneDesktop = { ...api, ...more } as unknown as LoopPlaneDesktopApi;
  render(
    <DesktopI18nProvider>
      <App transport={new SidecarTransport(api as unknown as DesktopApi)} />
    </DesktopI18nProvider>,
  );
  return { opened, ready: () => act(async () => status?.({ method: "runtime.state", params: { state: "ready" } })) };
}

const stopped = (waiting: "file-change" | "action" | null = "file-change") => ({ session_id: "s-stopped", waiting });
const note = () => screen.queryByTestId("stopped-by-reload");
const row = (title: string) => screen.findByRole("button", { name: new RegExp(`^${title}`) });

async function say(text: string) {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
}

/** An answer that comes when the test says so. */
function later<T>() {
  let give!: (value: T) => void;
  const answer = new Promise<T>((resolve) => {
    give = resolve;
  });
  return { answer, give };
}

describe("a run that a reload of the window stopped (#180)", () => {
  afterEach(() => {
    localStorage.clear();
    delete window.loopplaneDesktop;
  });

  it.each([
    ["file-change", LINES["file-change"]],
    ["action", LINES.action],
    [null, LINES.none],
  ] as const)("opens its conversation and says so after the last message (%s)", async (waiting, line) => {
    const page = startPage(async () => stopped(waiting));

    const said = await screen.findByTestId("stopped-by-reload");
    expect(said).toHaveAttribute("role", "status");
    expect([...said.children].map((child) => child.textContent)).toEqual([
      "The window was reloaded, so this run was stopped",
      line,
    ]);
    expect(page.opened).toEqual(["s-stopped"]);
    expect(await row("Install steps")).toHaveAttribute("aria-current", "true");
    expect(screen.getByTestId("messages").lastElementChild).toBe(said);
    expect(screen.getByText("Answered in s-stopped").compareDocumentPosition(said)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("says it in zh-TW", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    startPage(async () => stopped());
    expect(await screen.findByTestId("stopped-by-reload")).toHaveTextContent(
      "視窗重新載入，這次執行已停止等待核可的變更沒有執行，先前的內容都保留。傳送訊息就能繼續。",
    );
  });

  it("belongs to that conversation, and goes once a message is sent there", async () => {
    startPage(async () => stopped());
    await screen.findByTestId("stopped-by-reload");

    fireEvent.click(await row("Other talk"));
    await screen.findByText("Answered in s-other");
    expect(note()).toBeNull();
    await say("hello");
    await screen.findByText("Sure.");
    fireEvent.click(await row("Install steps"));
    expect(await screen.findByTestId("stopped-by-reload")).toBeInTheDocument();

    await say("/cost");
    await screen.findByText("No cost yet.");
    expect(note()).toBeInTheDocument();
    await say("go on");
    await waitFor(() => expect(note()).toBeNull());
    await screen.findByText("Sure.");
    fireEvent.click(await row("Other talk"));
    await screen.findByText("Answered in s-other");
    fireEvent.click(await row("Install steps"));
    await screen.findByText("Answered in s-stopped");
    expect(note()).toBeNull();
  });

  it("does not take the person away from a conversation they opened before the answer came", async () => {
    const { answer, give } = later<unknown>();
    const page = startPage(() => answer);
    fireEvent.click(await row("Other talk"));
    await act(async () => give(stopped()));

    expect(await screen.findByText("Answered in s-other")).toBeInTheDocument();
    expect(page.opened).toEqual(["s-other"]);
    expect(note()).toBeNull();
    fireEvent.click(await row("Install steps"));
    expect(await screen.findByTestId("stopped-by-reload")).toBeInTheDocument();
  });

  it("does not take the person away from a conversation they started before the answer came", async () => {
    const { answer, give } = later<unknown>();
    const page = startPage(() => answer);
    await row("Other talk");
    await say("hello");
    await screen.findByText("Sure.");
    await act(async () => give(stopped()));

    expect(page.opened).toEqual([]);
    expect(screen.getByText("hello")).toBeInTheDocument();
  });

  it("asks once, and again when the runtime is ready if the question failed", async () => {
    const take = vi.fn<() => Promise<unknown>>().mockRejectedValueOnce(new Error("no handler")).mockResolvedValue(stopped());
    const page = startPage(take);
    await row("Other talk");
    expect(note()).toBeNull();

    await page.ready();
    await screen.findByTestId("stopped-by-reload");
    await page.ready();
    expect(take).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["no run was stopped", async () => null],
    ["the answer has another shape", async () => ({ session_id: 3, waiting: "soon" })],
    ["the preload has no such question", undefined],
  ])("shows the start page as before when %s", async (_why, take) => {
    const page = startPage(take);
    await row("Other talk");
    expect(await screen.findByText("Start a conversation")).toBeInTheDocument();
    expect(note()).toBeNull();
    expect(page.opened).toEqual([]);
  });

  it("does not offer to set up a provider because the question came before main could answer", async () => {
    const get = vi.fn<() => Promise<unknown>>().mockRejectedValueOnce(new Error("no handler")).mockResolvedValue({ provider: "openai" });
    const page = startPage(undefined, { providers: { get } });
    await row("Other talk");
    await page.ready();
    await waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(1));
    await act(async () => undefined);
    expect(screen.queryByRole("button", { name: "Set up a provider" })).toBeNull();
  });
});
