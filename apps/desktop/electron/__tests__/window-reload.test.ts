/**
 * A reload of the window lets go of what the old page had open, and the new page can ask once
 * which run that stopped (#180).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { IPC } from "../ipc-channels";
import { registerDesktopIpcHandlers } from "../ipc-handlers";
import { SidecarRpcClient } from "../sidecar-rpc";
import type { IpcEventLike } from "../window-security";
import {
  createChildProcessDouble,
  createIpcSenderFrom,
  createWebContentsDouble,
  desktopInitializeResult,
  TRUSTED_HANDLER_OPTIONS,
} from "./helpers";

const electron = vi.hoisted(() => ({ exposed: {} as Record<string, unknown>, invoke: vi.fn() }));

vi.mock("electron", () => ({
  contextBridge: {
    exposeInMainWorld(name: string, value: unknown) {
      electron.exposed[name] = value;
    },
  },
  ipcRenderer: { invoke: electron.invoke, on: vi.fn(), removeListener: vi.fn() },
}));

type Listener = (event: IpcEventLike, ...args: unknown[]) => unknown | Promise<unknown>;
type Sent = { id: string; method: string; params: Record<string, unknown> };

const RELEASE = "session.releaseInteractive";
const CREATE = "session.createInteractive";
const SUBMIT = "interaction.submit";

const unhandled = vi.fn();
beforeEach(() => {
  unhandled.mockClear();
  process.on("unhandledRejection", unhandled);
});
afterEach(async () => {
  await tick();
  process.off("unhandledRejection", unhandled);
  expect(unhandled).not.toHaveBeenCalled();
});

const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

/** A client whose sidecar answers only when the test says so. */
async function connected() {
  const child = createChildProcessDouble();
  const rpc = new SidecarRpcClient({ child });
  const started = rpc.start();
  const sent = () => child.written.map((line) => JSON.parse(line) as Sent).slice(1);
  const init = JSON.parse(child.written[0]!) as Sent;
  const frame = (body: Record<string, unknown>) => child.emitStdout(JSON.stringify({ jsonrpc: "2.0", ...body }));
  frame({ id: init.id, result: desktopInitializeResult() });
  await started;

  let seq = 0;
  const notify = (method: string, params: Record<string, unknown>) =>
    frame({ method, params: { notification_seq: ++seq, ...params } });
  const of = (method: string) => sent().filter((request) => request.method === method);
  /** Answer the newest request of this method. */
  const reply = async (method: string, result: unknown) => {
    frame({ id: of(method).at(-1)!.id, result });
    await tick();
  };
  const refuse = async (method: string) => {
    frame({ id: of(method).at(-1)!.id, error: { code: -32002, message: "Not found" } });
    await tick();
  };
  const request = (method: string, params: Record<string, unknown> = {}) => {
    const answer = rpc.request(method, params);
    answer.catch(() => undefined);
    return answer;
  };
  const ids = (n: number) => ({ session_id: `s-${n}`, subscription_id: `sub-${n}` });
  const open = async (n = 1) => {
    void request(CREATE);
    await reply(CREATE, ids(n));
  };
  const event = (n: number, type: string, payload: Record<string, unknown>) =>
    notify("runtime.event", { ...ids(n), event: { type, payload } });
  const ask = (n: number, tool: string, id = "r1") => event(n, "approval-requested", { request_id: id, tool_name: tool });
  /** The run of conversation `n` ends, as the sidecar says it: the outcome, then the answer to submit. */
  const ends = async (n: number, reason: string) => {
    notify("runtime.outcome", { ...ids(n), reason, turns: 1 });
    await reply(SUBMIT, { ...ids(n), termination_reason: reason, turns_taken: 1 });
  };
  const answered = new Set<string>();
  /** The sidecar has let go of conversation `n`, and answers everyone who asked for that. */
  const released = async (n: number) => {
    notify("runtime.subscriptionClosed", { ...ids(n), reason: "released", history_readable: true });
    for (const { id, params } of of(RELEASE)) {
      if (params.subscription_id !== `sub-${n}` || answered.has(id)) continue;
      answered.add(id);
      frame({ id, result: { released: true, subscription_id: `sub-${n}` } });
    }
    await tick();
  };
  const releases = () => of(RELEASE).map(({ params }) => params.subscription_id);
  return { child, rpc, of, reply, refuse, request, ids, open, event, ask, ends, released, releases };
}

type Connected = Awaited<ReturnType<typeof connected>>;

/** Conversation 1 with a run going. */
async function running() {
  const c = await connected();
  await c.open(1);
  void c.request(SUBMIT, { subscription_id: "sub-1", prompt: "go" });
  return c;
}

async function reloadStopping(c: Connected) {
  c.rpc.releaseForReload();
  await c.ends(1, "cancelled");
  await c.released(1);
}

describe("what the old page had open", () => {
  it("is released, whether its run is going or over, and what is closed is not", async () => {
    const c = await connected();
    await c.open(1);
    await c.open(2);
    void c.request(SUBMIT, { subscription_id: "sub-2", prompt: "go" });
    await c.ends(2, "natural-completion");
    await c.open(3);
    void c.request(RELEASE, { subscription_id: "sub-3" });
    await c.released(3);

    c.rpc.releaseForReload();
    expect(c.releases().slice(1)).toEqual(["sub-1", "sub-2"]);
    expect(c.of(RELEASE)[1]!.params.mutation_id).toMatch(/^mut-/);
  });

  it.each([CREATE, "session.resumeInteractive"])("is released when the reply to %s comes after the reload", async (method) => {
    const c = await connected();
    void c.request(method, { session_id: "s-1" });
    c.rpc.releaseForReload();
    expect(c.releases()).toEqual([]);
    await c.reply(method, c.ids(1));
    expect(c.releases()).toEqual(["sub-1"]);
  });

  it("leaves what the new page opens alone", async () => {
    const c = await connected();
    c.rpc.releaseForReload();
    await tick();
    await c.open(2);
    expect(c.releases()).toEqual([]);
  });

  it("is gone before the new page opens a conversation, so that one is not refused as busy", async () => {
    const c = await running();
    c.rpc.releaseForReload();
    const opening = c.request("session.resumeInteractive", { session_id: "s-9" });
    await tick();
    expect(c.of("session.resumeInteractive")).toEqual([]);
    await c.ends(1, "cancelled");
    expect(c.of("session.resumeInteractive")).toEqual([]);
    await c.released(1);
    await c.reply("session.resumeInteractive", c.ids(9));
    await expect(opening).resolves.toEqual(c.ids(9));
    expect(c.releases()).toEqual(["sub-1"]);
  });

  it("does not open what a page asked for that was reloaded while it waited", async () => {
    const c = await running();
    c.rpc.releaseForReload();
    const opening = c.request(CREATE);
    c.rpc.releaseForReload();
    await c.ends(1, "cancelled");
    await c.released(1);
    await expect(opening).rejects.toThrow();
    expect(c.of(CREATE)).toHaveLength(1);
  });

  it("does not matter to a sidecar that refuses the release, is shutting down or is gone", async () => {
    const refusing = await connected();
    await refusing.open(1);
    refusing.rpc.releaseForReload();
    await refusing.refuse(RELEASE);
    await refusing.open(2);
    expect(refusing.rpc.connectionState).toBe("ready");

    const closing = await connected();
    void closing.request(CREATE);
    closing.rpc.releaseForReload();
    void closing.rpc.shutdown();
    closing.rpc.releaseForReload();
    await tick();
    expect(closing.releases()).toEqual([]);
    closing.child.emitExit(0);

    const gone = await running();
    gone.child.emitExit(1);
    gone.rpc.releaseForReload();
    expect(gone.releases()).toEqual([]);
    await expect(gone.rpc.takeStoppedByReload()).resolves.toBeNull();
  });
});

describe("what the new page is told", () => {
  it("names the conversation once, and only after it was let go", async () => {
    const c = await running();
    c.rpc.releaseForReload();
    const told = vi.fn();
    void c.rpc.takeStoppedByReload().then(told);
    await c.ends(1, "cancelled");
    expect(told).not.toHaveBeenCalled();
    await c.released(1);
    expect(told).toHaveBeenCalledWith({ session_id: "s-1", waiting: null });
    await expect(c.rpc.takeStoppedByReload()).resolves.toBeNull();
  });

  it.each([
    ["write_file", "file-change"],
    ["edit_file", "file-change"],
    ["run_command", "action"],
  ])("says that %s waited for an answer", async (tool, waiting) => {
    const c = await running();
    c.ask(1, tool);
    c.rpc.releaseForReload();
    // Cancelling the run denies the request; nobody answered it.
    c.event(1, "approval-resolved", { request_id: "r1", decision: "deny" });
    await c.ends(1, "cancelled");
    await c.released(1);
    await expect(c.rpc.takeStoppedByReload()).resolves.toEqual({ session_id: "s-1", waiting });
  });

  it("does not call a change unmade that was answered before the reload", async () => {
    const c = await running();
    c.ask(1, "write_file");
    void c.request("interaction.answerApproval", { subscription_id: "sub-1", request_id: "r1", allow: true });
    await reloadStopping(c);
    await expect(c.rpc.takeStoppedByReload()).resolves.toEqual({ session_id: "s-1", waiting: null });
  });

  it("keeps a waiting request when the approval model settles another call", async () => {
    const c = await running();
    c.ask(1, "write_file");
    c.event(1, "approval-resolved", { request_id: "r2", call_id: "c2", resolution_source: "model", decision: "allow", review_reason: "requested" });
    await reloadStopping(c);
    await expect(c.rpc.takeStoppedByReload()).resolves.toEqual({ session_id: "s-1", waiting: "file-change" });
  });

  it("forgets a request that a rule answered", async () => {
    const c = await running();
    c.ask(1, "write_file");
    c.event(1, "approval-resolved", { request_id: "r1", decision: "allow" });
    await reloadStopping(c);
    await expect(c.rpc.takeStoppedByReload()).resolves.toEqual({ session_id: "s-1", waiting: null });
  });

  it.each(["natural-completion", "unrecoverable-error"])("is nothing when the run had ended by itself (%s)", async (reason) => {
    const c = await running();
    c.rpc.releaseForReload();
    await c.ends(1, reason);
    await c.released(1);
    await expect(c.rpc.takeStoppedByReload()).resolves.toBeNull();
  });

  it("is nothing when the person had stopped the run, when it never started, or when none was going", async () => {
    const stopped = await running();
    void stopped.request("interaction.cancel", { subscription_id: "sub-1" });
    await reloadStopping(stopped);
    await expect(stopped.rpc.takeStoppedByReload()).resolves.toBeNull();

    const refused = await running();
    refused.rpc.releaseForReload();
    await refused.refuse(SUBMIT);
    await refused.released(1);
    await expect(refused.rpc.takeStoppedByReload()).resolves.toBeNull();

    const idle = await connected();
    await idle.open(1);
    idle.rpc.releaseForReload();
    await idle.released(1);
    await expect(idle.rpc.takeStoppedByReload()).resolves.toBeNull();
  });

  it("outlives a reload that stops nothing, also one that comes while a page waits for the answer", async () => {
    const c = await running();
    c.rpc.releaseForReload();
    const old = c.rpc.takeStoppedByReload();
    c.rpc.releaseForReload();
    await c.ends(1, "cancelled");
    await c.released(1);
    await expect(old).resolves.toBeNull();
    c.rpc.releaseForReload();
    await expect(c.rpc.takeStoppedByReload()).resolves.toEqual({ session_id: "s-1", waiting: null });
  });
});

describe("over the IPC boundary", () => {
  function bind(takeStoppedByReload: () => Promise<unknown>) {
    const handlers = new Map<string, Listener>();
    registerDesktopIpcHandlers({
      ...TRUSTED_HANDLER_OPTIONS,
      ipcMain: { handle: (channel, listener) => void handlers.set(channel, listener) },
      rpc: { takeStoppedByReload } as unknown as SidecarRpcClient,
    });
    const from = (url: string) => createIpcSenderFrom(createWebContentsDouble({ url }));
    return (url: string, ...args: unknown[]) =>
      Promise.resolve().then(() => handlers.get(IPC.sessionTakeStoppedByReload)!(from(url), ...args));
  }
  const PAGE = TRUSTED_HANDLER_OPTIONS.expectedSenderUrl;

  it("answers the window's page, and no other page or input", async () => {
    const take = vi.fn(async () => ({ session_id: "s-1", waiting: "action" }));
    const invoke = bind(take);
    await expect(invoke("https://example.com/")).rejects.toThrow();
    await expect(invoke(PAGE, { sessionId: "s-1" })).rejects.toThrow();
    expect(take).not.toHaveBeenCalled();
    await expect(invoke(PAGE)).resolves.toEqual({ session_id: "s-1", waiting: "action" });
  });

  it("is a method of its own in the preload", async () => {
    await import("../preload");
    const api = electron.exposed.loopplaneDesktop as { sessions: { takeStoppedByReload(): unknown } };
    api.sessions.takeStoppedByReload();
    expect(electron.invoke).toHaveBeenLastCalledWith(IPC.sessionTakeStoppedByReload);
  });
});
