/** A conversation is named after its first message, as in the web app. */

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";

import { App } from "../App";
import type { LoopPlaneDesktopApi } from "../global";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

/** Runs wait for `end`, and a rename is answered only after the run, as the sidecar does. */
function startPage(renameFails = false) {
  const stored: Array<{ session_id: string; title: string | null; starred: boolean }> = [];
  let ended = Promise.resolve();
  let end = () => {};
  let push: ((payload: unknown) => void) | null = null;
  let opened = 0;
  const rename = vi.fn(async (sessionId: string, title: string) => {
    await ended;
    if (renameFails) throw new Error("refused");
    stored.find((session) => session.session_id === sessionId)!.title = title;
  });
  const open = async (session_id: string) => ({ session_id, subscription_id: `sub-${++opened}` });
  const api = {
    app: { status: async () => ({ ready: true }), subscribeStatus: () => () => undefined },
    sessions: {
      list: async () => ({ sessions: stored.map((session) => ({ ...session })) }),
      history: async (session_id: string) => ({ session_id, entries: [] }),
      createInteractive: () => open("s-new"),
      resumeInteractive: ({ sessionId }: { sessionId: string }) => open(sessionId),
      releaseInteractive: async () => ({ released: true }),
      rename,
    },
    projects: { list: async () => ({ projects: [] }) },
    workspaces: { list: async () => ({ workspaces: [] }), probe: async () => ({ workspaces: [] }) },
    interaction: {
      submit: async (subscription_id: string) => {
        ended = new Promise((resolve) => {
          end = resolve;
        });
        push?.({
          method: "runtime.event",
          params: { event: { type: "assistant-output-increment", payload: { text: "Sure.", turn_index: 0 } } },
        });
        await ended;
        if (stored.length === 0) stored.push({ session_id: "s-new", title: null, starred: false });
        return { accepted: true, subscription_id, session_id: "s-new", termination_reason: "natural-completion", turns_taken: 1 };
      },
      subscribe: (_id: string, next: (payload: unknown) => void) => {
        push = next;
        return () => undefined;
      },
    },
  };
  window.loopplaneDesktop = api as unknown as LoopPlaneDesktopApi;
  render(
    <DesktopI18nProvider>
      <App transport={new SidecarTransport(api as unknown as DesktopApi)} />
    </DesktopI18nProvider>,
  );
  return { rename, endRun: () => act(async () => end()) };
}

async function say(text: string) {
  fireEvent.change(await screen.findByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
  await screen.findAllByText("Sure.");
}

const rowTitle = () => document.querySelector(".conversation-row .conversation-title")?.textContent;
const heading = (name: string) => screen.queryByRole("heading", { name });

describe("the name of a new conversation", () => {
  afterEach(() => {
    localStorage.clear();
    delete window.loopplaneDesktop;
  });

  it("is its first message, already while the run goes on, and is stored once", async () => {
    const page = startPage();
    await say("  Tidy the\n install steps ");
    await waitFor(() => expect(rowTitle()).toBe("Tidy the install steps"));
    expect(heading("Tidy the install steps")).not.toBeNull();
    expect(page.rename).toHaveBeenCalledWith("s-new", "Tidy the install steps");

    await page.endRun();
    await waitFor(() => expect(screen.getByRole("button", { name: "LoopPlane smoke submit" })).toBeInTheDocument());
    expect(rowTitle()).toBe("Tidy the install steps");

    await say("And now the rest");
    await page.endRun();
    expect(rowTitle()).toBe("Tidy the install steps");
    expect(page.rename).toHaveBeenCalledTimes(1);
  });

  it("stays the plain one when it could not be stored", async () => {
    const page = startPage(true);
    await say("Tidy the install steps");
    await waitFor(() => expect(rowTitle()).toBe("Tidy the install steps"));
    await page.endRun();
    await waitFor(() => expect(rowTitle()).toBe("New conversation"));
  });
});
