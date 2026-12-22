import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { SidecarTransport, WorkspacePresence } from "../sidecar";

// 096 US4 (FR-018 to FR-020): the window asks the sidecar whether each bound
// folder is still there, without a message and without `workspace.revalidate`.
// Fake timers drive the eight-second schedule and the five-second timeout.

const w1 = { id: "w1", label: "loopplane", availability: "available", actions: [] };
const w2 = { id: "w2", label: "other-repo", availability: "available", actions: [] };

let visibility: "visible" | "hidden" = "visible";

function setVisibility(next: "visible" | "hidden") {
  visibility = next;
  document.dispatchEvent(new Event("visibilitychange"));
}

type Pending = { resolve: (entries: WorkspacePresence[]) => void; reject: (error: unknown) => void };

function setup(folders = [w1, w2]) {
  const pending: Pending[] = [];
  const probeWorkspaces = vi.fn(
    () =>
      new Promise<WorkspacePresence[]>((resolve, reject) => {
        pending.push({ resolve, reject });
      }),
  );
  const revalidateWorkspace = vi.fn(async () => ({}));
  let current = [...folders];
  const removeWorkspace = vi.fn(async (id: string) => {
    current = current.filter((folder) => folder.id !== id);
    return { removed: true, workspace_id: id };
  });
  const run = vi.fn(async function* () {
    yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } };
  });
  const transport = {
    run,
    answerApproval: () => undefined,
    answerQuestion: () => undefined,
    cancel: () => undefined,
    status: async () => ({ ready: true }),
    dispose: async () => undefined,
    listSessions: async () => [],
    listProjects: async () => [],
    listWorkspaces: async () => current.map((folder) => ({ ...folder })),
    setDraft: () => undefined,
    clearDraft: () => undefined,
    activeSessionId: null,
    activeSubscriptionId: null,
    probeWorkspaces,
    revalidateWorkspace,
    removeWorkspace,
  } as unknown as SidecarTransport;
  const view = render(
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>,
  );
  return { pending, probeWorkspaces, revalidateWorkspace, removeWorkspace, run, view };
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** Resolve the n-th probe (0-based) and let the window apply it. */
async function answer(pending: Pending[], index: number, entries: WorkspacePresence[]) {
  await act(async () => {
    pending[index]!.resolve(entries);
    await vi.advanceTimersByTimeAsync(0);
  });
}

const missingLabel = () => screen.queryAllByText("Missing");

beforeEach(() => {
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
});

describe("the window checks its folders on a schedule (096 FR-018)", () => {
  it("probes every eight seconds while visible, and not before", async () => {
    const { probeWorkspaces, pending } = setup();
    await advance(0);
    await advance(7_999);
    expect(probeWorkspaces).toHaveBeenCalledTimes(0);

    await advance(1);
    expect(probeWorkspaces).toHaveBeenCalledTimes(1);
    await answer(pending, 0, []);
    await advance(8_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(2);
  });

  it("does not probe while the window is hidden, and probes once when it is visible again", async () => {
    const { probeWorkspaces } = setup();
    await advance(0);
    act(() => setVisibility("hidden"));
    await advance(60_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(0);

    act(() => setVisibility("visible"));
    await advance(0);
    expect(probeWorkspaces).toHaveBeenCalledTimes(1);
  });

  it("probes once when the window regains focus", async () => {
    const { probeWorkspaces } = setup();
    await advance(0);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(probeWorkspaces).toHaveBeenCalledTimes(1);
  });

  it("does not probe while hidden even when focus arrives", async () => {
    const { probeWorkspaces } = setup();
    await advance(0);
    act(() => setVisibility("hidden"));
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(probeWorkspaces).toHaveBeenCalledTimes(0);
  });

  it("does not probe when there is no folder", async () => {
    const { probeWorkspaces } = setup([]);
    await advance(0);
    await advance(40_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(probeWorkspaces).toHaveBeenCalledTimes(0);
  });

  it("stops its timer and listeners when the window unmounts", async () => {
    const { probeWorkspaces, view } = setup();
    await advance(0);
    view.unmount();
    act(() => {
      window.dispatchEvent(new Event("focus"));
      setVisibility("visible");
    });
    await advance(60_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("what a reply shows (096 FR-018 to FR-020)", () => {
  it("shows a folder that is gone as missing, with no message sent and no revalidate", async () => {
    const { pending, run, revalidateWorkspace } = setup();
    await advance(0);
    expect(missingLabel()).toHaveLength(0);

    await advance(8_000);
    await answer(pending, 0, [
      { id: "w1", present: false },
      { id: "w2", present: true },
    ]);

    // w1 is the folder in use: its line above the composer says it cannot be used.
    const line = screen.getByTestId("folder-unavailable-line");
    expect(line).toHaveTextContent("loopplane");
    expect(line).toHaveTextContent("can no longer be used");
    expect(missingLabel().length).toBeGreaterThan(0);
    expect(run).not.toHaveBeenCalled();
    expect(revalidateWorkspace).not.toHaveBeenCalled();
  });

  it.each([
    ["en", "Ask about loopplane, or anything else.", "Relink the folder to ask about its files, or ask about anything else."],
    ["zh-TW", "可以問 loopplane 裡的檔案,或任何其他事情。", "重新連結資料夾後,就可以問裡面的檔案。也可以直接問其他事情。"],
  ] as const)("does not offer to ask about a folder that is gone (%s, #111)", async (locale, offer, relink) => {
    localStorage.setItem("loopplane-locale", locale);
    try {
      const { pending } = setup();
      await advance(0);
      expect(screen.getByText(offer)).toBeInTheDocument();

      await advance(8_000);
      await answer(pending, 0, [{ id: "w1", present: false }]);
      expect(screen.queryByText(offer)).not.toBeInTheDocument();
      expect(screen.getByText(relink)).toBeInTheDocument();

      await advance(8_000);
      await answer(pending, 1, [{ id: "w1", present: true }]);
      expect(screen.getByText(offer)).toBeInTheDocument();
    } finally {
      localStorage.clear();
    }
  });

  it("restores the stored availability when the folder is present again", async () => {
    const { pending } = setup();
    await advance(0);
    await advance(8_000);
    await answer(pending, 0, [{ id: "w1", present: false }]);
    expect(screen.getByTestId("folder-unavailable-line")).toBeInTheDocument();

    await advance(8_000);
    await answer(pending, 1, [{ id: "w1", present: true }]);
    expect(screen.queryByTestId("folder-unavailable-line")).not.toBeInTheDocument();
    expect(missingLabel()).toHaveLength(0);
  });

  it("shows several missing folders at once", async () => {
    const { pending } = setup();
    await advance(0);
    await advance(8_000);
    await answer(pending, 0, [
      { id: "w1", present: false },
      { id: "w2", present: false },
    ]);

    const sidebar = document.querySelector(".session-sidebar") ?? document.body;
    const other = within(sidebar as HTMLElement).getByText("other-repo");
    expect(other.closest("li")).toHaveTextContent(/Missing/);
    expect(screen.getByTestId("folder-unavailable-line")).toBeInTheDocument();
  });

  it("leaves a folder as it is when a reply does not list it, and ignores ids it does not know", async () => {
    const { pending } = setup();
    await advance(0);
    await advance(8_000);
    await answer(pending, 0, [{ id: "w1", present: false }]);
    await advance(8_000);
    await answer(pending, 1, [{ id: "not-listed", present: false }, { id: "w2", present: true }]);

    expect(screen.getByTestId("folder-unavailable-line")).toBeInTheDocument();
    expect(missingLabel().length).toBeGreaterThan(0);
  });

  it("does not bring back a folder removed while its probe was in flight", async () => {
    const { pending, removeWorkspace } = setup();
    await advance(0);
    await advance(8_000);
    expect(pending).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Remove folder loopplane" }));
    await advance(0);
    expect(removeWorkspace).toHaveBeenCalledWith("w1");

    await answer(pending, 0, [{ id: "w1", present: false }]);
    expect(screen.queryByTestId("folder-unavailable-line")).not.toBeInTheDocument();
    expect(missingLabel()).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Remove folder loopplane" })).toBeNull();
  });
});

describe("a slow or failed probe (096 review of the sidecar queue)", () => {
  it("shows nothing for a probe that fails or times out", async () => {
    const { pending, probeWorkspaces } = setup();
    await advance(0);
    await advance(8_000);
    await act(async () => {
      pending[0]!.reject(new Error("desktop.error.busy"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(missingLabel()).toHaveLength(0);
    expect(screen.queryByTestId("folder-unavailable-line")).not.toBeInTheDocument();

    // A probe that never answers: nothing changes when its time is up.
    await advance(8_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(2);
    await advance(6_000);
    expect(missingLabel()).toHaveLength(0);
  });

  it("keeps a folder missing when a later probe fails", async () => {
    const { pending } = setup();
    await advance(0);
    await advance(8_000);
    await answer(pending, 0, [{ id: "w1", present: false }]);
    await advance(8_000);
    await act(async () => {
      pending[1]!.reject(new Error("boom"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByTestId("folder-unavailable-line")).toBeInTheDocument();
  });

  it("starts no second probe while the first is still within its five seconds", async () => {
    const { probeWorkspaces } = setup();
    await advance(0);
    await advance(8_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(1);

    await advance(4_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(probeWorkspaces).toHaveBeenCalledTimes(1);
  });

  it("lets the next tick start a new probe once the unanswered one has timed out", async () => {
    const { probeWorkspaces } = setup();
    await advance(0);
    await advance(8_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(1);

    await advance(8_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(2);
  });

  it("never lets unanswered probes pile up past two", async () => {
    const { probeWorkspaces } = setup();
    await advance(0);
    await advance(8_000 * 10);
    expect(probeWorkspaces).toHaveBeenCalledTimes(2);

    // A focus after the timeout is held to the same cap.
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await advance(0);
    expect(probeWorkspaces).toHaveBeenCalledTimes(2);
  });

  it("frees a slot when an old probe finally answers", async () => {
    const { pending, probeWorkspaces } = setup();
    await advance(0);
    await advance(8_000 * 4);
    expect(probeWorkspaces).toHaveBeenCalledTimes(2);

    await answer(pending, 0, []);
    await advance(8_000);
    expect(probeWorkspaces).toHaveBeenCalledTimes(3);
  });

  it("drops a reply older than one already applied", async () => {
    const { pending } = setup();
    await advance(0);
    await advance(8_000);
    await advance(8_000);
    expect(pending).toHaveLength(2);

    // The newer probe answers first: w1 is gone.
    await answer(pending, 1, [{ id: "w1", present: false }]);
    expect(screen.getByTestId("folder-unavailable-line")).toBeInTheDocument();

    // The older one, from before, says present: it must not undo the newer answer.
    await answer(pending, 0, [{ id: "w1", present: true }]);
    expect(screen.getByTestId("folder-unavailable-line")).toBeInTheDocument();
  });
});
