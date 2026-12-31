/**
 * The file-change grant in the window (ADR 0031): the offer in the approval block, the line
 * under the message box that takes it back, and the marks. The window talks to a fake runtime
 * through the real transport.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

type Decision = { allow: boolean; scope?: string };
type Asked = { tool_name: string; session_grant_offered?: boolean };
type Reply = { subscription_id: string; file_changes_granted?: boolean };

const FOLDER = { id: "w1", label: "loopplane", availability: "available", actions: [] };

function fakeRuntime(asked: Asked = { tool_name: "edit_file", session_grant_offered: true }) {
  const answers: Decision[] = [];
  const revoked: string[] = [];
  const takeBacks: Array<{ confirm: (reply?: Partial<Reply>) => void; fail: () => void }> = [];
  const handlers = new Map<string, (payload: unknown) => void>();
  let answered: (decision: Decision) => void = () => undefined;
  let subscription = "";
  let subscriptions = 0;
  let finish: () => void = () => undefined;
  let messages = 0;
  let granted = false;
  /** What a reopening does besides opening; a test may hold it, fail it, or give another folder. */
  const reopening = { before: async () => undefined as void, keeps: true };

  const push = (type: string, payload: Record<string, unknown>) =>
    handlers.get(subscription)?.({ method: "runtime.event", params: { event: { type, payload } } });
  const call = (id: string, path: string) => push("tool-call-started", { call_id: id, tool_name: "edit_file", input: { path } });
  const completed = (id: string) => push("tool-call-completed", { call_id: id, outcome: "success", outputs: [] });
  const open = () => {
    subscriptions += 1;
    subscription = `sub-${subscriptions}`;
    return { session_id: "s-1", subscription_id: subscription };
  };

  const api = {
    app: { status: async () => ({ ready: true }), shutdown: async () => ({ ok: true }), subscribeStatus: () => () => undefined },
    sessions: {
      list: async () => ({ sessions: [] }),
      history: async () => ({ entries: [] }),
      createInteractive: async () => open(),
      resumeInteractive: async (input: { continuesSubscriptionId?: string }) => {
        const follows = input.continuesSubscriptionId === subscription;
        await reopening.before();
        granted &&= follows && reopening.keeps;
        return { ...open(), ...(follows ? { file_changes_granted: granted } : {}) };
      },
      releaseInteractive: async () => ({ released: true }),
    },
    workspaces: { list: async () => ({ workspaces: [FOLDER] }), probe: async () => ({ workspaces: [] }), revalidate: async () => ({}) },
    interaction: {
      submit: async () => {
        messages += 1;
        if (granted) {
          call(`m${messages}`, "later.py");
          completed(`m${messages}`);
          await new Promise<void>((resolve) => (finish = resolve));
          return { accepted: true, termination_reason: "natural-completion", turns_taken: 1 };
        }
        call("c1", "a.py");
        push("approval-requested", { request_id: "r1", call_id: "c1", input_summary: "a.py", ...asked });
        const decision = await new Promise<Decision>((resolve) => (answered = resolve));
        granted = decision.allow && decision.scope === "session";
        push("approval-resolved", { request_id: "r1", decision: decision.allow ? "allow" : "deny", scope: decision.scope, file_changes_granted: granted });
        completed("c1");
        call("c2", "b.py");
        completed("c2");
        await new Promise<void>((resolve) => (finish = resolve));
        return { accepted: true, termination_reason: "natural-completion", turns_taken: 1 };
      },
      cancel: async () => ({}),
      answerApproval: async (_subscription: string, _request: string, decision: Decision) => {
        answers.push(decision);
        answered(decision);
        return {};
      },
      revokeFileChangeGrant: (id: string) => {
        revoked.push(id);
        return new Promise<Reply>((resolve, reject) =>
          takeBacks.push({
            confirm: (reply = {}) => {
              granted = reply.file_changes_granted ?? false;
              resolve({ subscription_id: id, file_changes_granted: false, ...reply });
            },
            fail: () => reject(new Error("desktop.error.runtime")),
          }),
        );
      },
      subscribe: (id: string, next: (payload: unknown) => void) => {
        handlers.set(id, next);
        return () => handlers.delete(id);
      },
    },
  };
  return {
    api: api as unknown as DesktopApi,
    push,
    answers,
    revoked,
    takeBacks,
    reopening,
    finish: () => act(async () => finish()),
  };
}

function open(runtime = fakeRuntime()) {
  const transport = new SidecarTransport(runtime.api);
  render(
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>,
  );
  return { ...runtime, transport };
}

async function send(text = "change the files") {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
  });
}

const approval = () => within(screen.getByTestId("approval"));
const line = () => screen.queryByTestId("file-grant-line");
const cards = () => screen.getAllByTestId("tool-card");
const context = () => document.querySelector(".session-context")!.textContent;

async function giveTheGrant() {
  const window = open();
  await waitFor(() => expect(context()).toContain("loopplane"));
  await send();
  fireEvent.click(approval().getByRole("checkbox"));
  await act(async () => {
    fireEvent.click(approval().getByRole("button", { name: "Allow, and stop asking" }));
  });
  return window;
}

afterEach(() => {
  localStorage.clear();
  delete (window as unknown as { loopplaneDesktop?: unknown }).loopplaneDesktop;
});

describe("the file-change grant in the window", () => {
  it("answers once while the box is unticked, and shows no line", async () => {
    const { answers } = open();
    await send();
    expect(approval().getByRole("checkbox")).not.toBeChecked();
    await act(async () => {
      fireEvent.click(approval().getByRole("button", { name: "Allow" }));
    });
    expect(answers).toEqual([{ allow: true, scope: "once" }]);
    expect(line()).not.toBeInTheDocument();
    expect(cards()[1]).not.toHaveTextContent("Not asked");
  });

  it("goes on asking about a call when the approval model answers another one", async () => {
    const { answers, push } = open();
    await send();
    await act(async () => {
      push("approval-resolved", { request_id: "r2", call_id: "c2", resolution_source: "model", decision: "allow", scope: "once", review_reason: "requested", file_changes_granted: null });
    });
    expect(answers).toEqual([]);
    await act(async () => {
      fireEvent.click(approval().getByRole("button", { name: "Deny" }));
    });
    expect(answers).toEqual([{ allow: false, scope: "once" }]);
  });

  it("denies once, whatever the box says", async () => {
    const { answers } = open();
    await send();
    fireEvent.click(approval().getByRole("checkbox"));
    await act(async () => {
      fireEvent.click(approval().getByRole("button", { name: "Deny" }));
    });
    expect(answers).toEqual([{ allow: false, scope: "once" }]);
    expect(line()).not.toBeInTheDocument();
  });

  it("says it is on under the message box and in the status strip, and marks what was not asked", async () => {
    const { answers } = await giveTheGrant();
    expect(answers).toEqual([{ allow: true, scope: "session" }]);
    const shown = screen.getByTestId("file-grant-line");
    expect(shown).toHaveAttribute("role", "status");
    expect(shown).toHaveTextContent("File changes no longer ask · loopplane folder, this conversation only");
    expect(document.querySelector("form.composer")!.compareDocumentPosition(shown) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(context()).toContain("File changes no longer ask");
    expect(context()).not.toContain("Asks before acting");
    await waitFor(() => expect(cards()[1]).toHaveTextContent("Not asked"));
    expect(cards()[0]).not.toHaveTextContent("Not asked");
  });

  it("removes the line only once the runtime confirms the take-back", async () => {
    const { revoked, takeBacks } = await giveTheGrant();
    const again = screen.getByRole("button", { name: "Ask again" });
    fireEvent.click(again);
    expect(revoked).toEqual(["sub-1"]);
    expect(again).toBeDisabled();
    expect(line()).toBeInTheDocument();
    await act(async () => takeBacks[0]!.confirm());
    expect(line()).not.toBeInTheDocument();
    expect(context()).not.toContain("File changes no longer ask");
    // The changes made without asking keep their mark.
    expect(cards()[1]).toHaveTextContent("Not asked");
  });

  it.each([
    ["the request fails", (takeBack: { fail: () => void }) => takeBack.fail()],
    ["the reply does not confirm it", (takeBack: { confirm: (reply: Partial<Reply>) => void }) => takeBack.confirm({ file_changes_granted: true })],
  ])("keeps the line and says so when %s", async (_name, answer) => {
    const { takeBacks, revoked } = await giveTheGrant();
    fireEvent.click(screen.getByRole("button", { name: "Ask again" }));
    await act(async () => answer(takeBacks[0]!));
    expect(screen.getByTestId("file-grant-line")).toHaveTextContent("Could not change this. File changes still do not ask.");
    const again = screen.getByRole("button", { name: "Ask again" });
    expect(again).toBeEnabled();
    fireEvent.click(again);
    expect(revoked).toHaveLength(2);
    expect(screen.getByTestId("file-grant-line")).not.toHaveTextContent("Could not change this");
  });

  it("forgets it when the conversation is left for a new one", async () => {
    const { finish } = await giveTheGrant();
    await finish();
    expect(line()).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    });
    expect(line()).not.toBeInTheDocument();
  });

  it("keeps it over the next messages, and still marks what was not asked", async () => {
    const { finish, transport, answers } = await giveTheGrant();
    for (const [text, subscription] of [["and one more", "sub-2"], ["and a third", "sub-3"]] as const) {
      await finish();
      expect(line()).toBeInTheDocument();
      await send(text);
      expect(transport.activeSubscriptionId).toBe(subscription);
      expect(line()).toBeInTheDocument();
      expect(context()).toContain("File changes no longer ask");
      const last = cards().at(-1)!;
      expect(last).toHaveTextContent("later.py");
      expect(last).toHaveTextContent("Not asked");
    }
    expect(answers).toHaveLength(1);
    await finish();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    });
    expect(line()).not.toBeInTheDocument();
  });

  it("shows it as it was while the next message reopens the conversation, then as the runtime says", async () => {
    const { finish, reopening } = await giveTheGrant();
    await finish();
    let go: () => void = () => undefined;
    reopening.before = () => new Promise((resolve) => (go = resolve));
    reopening.keeps = false; // the folder was linked to another place
    await send("and one more");
    expect(line()).toBeInTheDocument();
    await act(async () => go());
    expect(line()).not.toBeInTheDocument();
    expect(approval().getByRole("checkbox")).not.toBeChecked();
  });

  it("forgets it when the next message cannot reopen the conversation", async () => {
    const { finish, reopening, transport } = await giveTheGrant();
    await finish();
    reopening.before = async () => {
      throw new Error("desktop.error.not_found");
    };
    await send("and one more");
    expect(line()).not.toBeInTheDocument();
    expect(transport.activeSubscriptionId).toBeNull();
  });

  it.each([
    ["confirmed", (takeBack: { confirm: () => void }) => takeBack.confirm(), false],
    ["refused", (takeBack: { fail: () => void }) => takeBack.fail(), true],
  ])("follows a take-back over the next message when it is %s", async (_name, answer, stays) => {
    const { finish, reopening, takeBacks, revoked } = await giveTheGrant();
    await finish();
    let go: () => void = () => undefined;
    reopening.before = () => new Promise((resolve) => (go = resolve));
    await send("and one more");
    fireEvent.click(screen.getByRole("button", { name: "Ask again" }));
    expect(revoked).toEqual(["sub-1"]);
    await act(async () => go());
    expect(line()).toBeInTheDocument();
    await act(async () => answer(takeBacks[0]!));
    if (stays) {
      expect(line()).toHaveTextContent("Could not change this");
      expect(screen.getByRole("button", { name: "Ask again" })).toBeEnabled();
    } else {
      expect(line()).not.toBeInTheDocument();
    }
  });

  it("forgets it when the runtime stops", async () => {
    let emit: (event: unknown) => void = () => undefined;
    (window as unknown as { loopplaneDesktop: unknown }).loopplaneDesktop = {
      app: {
        subscribeStatus: (next: (event: unknown) => void) => {
          emit = next;
          return () => undefined;
        },
      },
    };
    await giveTheGrant();
    act(() => emit({ method: "runtime.state", params: { state: "failed", recovery: "restart_runtime" } }));
    expect(line()).not.toBeInTheDocument();
  });
});

it("answers once for a tool that the request offers no grant for (ADR 0031 D1)", async () => {
  const { answers } = open(fakeRuntime({ tool_name: "run_command" }));
  await send();
  fireEvent.click(approval().getByRole("button", { name: "Allow for this conversation" }));
  await waitFor(() => expect(answers).toEqual([{ allow: true, scope: "once" }]));
});

describe("the transport", () => {
  async function running() {
    const runtime = fakeRuntime();
    const transport = new SidecarTransport(runtime.api);
    const events = transport.run("go", { workspaceId: "w1" });
    await events.next();
    return { ...runtime, transport, events };
  }

  it("passes the scope of an answer, once unless told otherwise", async () => {
    const { transport, answers } = await running();
    transport.answerApproval("r1", true, "session");
    transport.answerApproval("r1", true);
    expect(answers).toEqual([{ allow: true, scope: "session" }, { allow: true, scope: "once" }]);
    expect(transport.activeWorkspaceId).toBe("w1");
  });

  it("confirms a take-back only on a reply that says the grant is off", async () => {
    const { transport, takeBacks, revoked } = await running();
    const confirmed = transport.revokeFileChangeGrant();
    takeBacks[0]!.confirm();
    await expect(confirmed).resolves.toBeUndefined();
    const unconfirmed = transport.revokeFileChangeGrant();
    takeBacks[1]!.confirm({ file_changes_granted: undefined });
    await expect(unconfirmed).rejects.toThrow();
    expect(revoked).toEqual(["sub-1", "sub-1"]);
    transport.resetConnection();
    await expect(transport.revokeFileChangeGrant()).rejects.toThrow();
  });

  it("tells a listener when the subscription it speaks to changes, and drops the old one's late news", async () => {
    const { transport, events } = await running();
    const changes = vi.fn();
    const stop = transport.onSubscriptionChange(changes);
    transport.answerApproval("r1", true, "session");
    // The news of the grant is queued; the conversation is let go before it is read.
    await transport.release();
    expect(changes).toHaveBeenCalledTimes(1);
    stop();
    await transport.resume("s-1");
    expect(changes).toHaveBeenCalledTimes(1);
    const next = await events.next();
    expect((next.value as { type: string }).type).not.toBe("approval-resolved");
  });
});

describe("the wording", () => {
  it("has the line and the offer in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const window = open();
    await send();
    expect(approval().getByRole("checkbox", { name: /檔案變更都不再問我/ })).toBeInTheDocument();
    fireEvent.click(approval().getByRole("checkbox"));
    await act(async () => {
      fireEvent.click(approval().getByRole("button", { name: "允許，之後不再問" }));
    });
    expect(screen.getByTestId("file-grant-line").textContent).toContain("檔案變更不再詢問 · ");
    expect(screen.getByRole("button", { name: "恢復詢問" })).toBeInTheDocument();
    expect(window.answers).toEqual([{ allow: true, scope: "session" }]);
  });
});
