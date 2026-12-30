/**
 * The file-change grant over the IPC boundary (ADR 0031): the scope of an approval answer
 * reaches the sidecar, and the take-back is a method of its own.
 */

import { describe, expect, it, vi } from "vitest";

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

async function registered() {
  const child = createChildProcessDouble();
  const rpc = new SidecarRpcClient({ child });
  const started = rpc.start();
  await Promise.resolve();
  const init = JSON.parse(child.written[0]!.trim()) as { id: string };
  child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id: init.id, result: desktopInitializeResult() }));
  await started;
  const handlers = new Map<string, Listener>();
  registerDesktopIpcHandlers({
    ...TRUSTED_HANDLER_OPTIONS,
    ipcMain: {
      handle: (channel: string, listener: Listener) => void handlers.set(channel, listener),
      removeHandler: (channel: string) => void handlers.delete(channel),
    },
    rpc,
  });
  const sender = createIpcSenderFrom(createWebContentsDouble({ url: "file:///app/dist/index.html" }));
  const sent = () =>
    JSON.parse(child.written[child.written.length - 1]!.trim()) as { id: string; method: string; params: Record<string, unknown> };
  const reply = (result: unknown) => child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id: sent().id, result }));
  const invoke = async (channel: string, params: unknown) => {
    const outcome = Promise.resolve(handlers.get(channel)!(sender, params));
    outcome.catch(() => undefined);
    await Promise.resolve();
    return outcome;
  };
  return { child, rpc, invoke, sent, reply };
}

describe("file-change grant IPC", () => {
  it.each(["once", "session"])("forwards an answer's %s scope to the sidecar", async (scope) => {
    const { invoke, sent, reply } = await registered();
    const done = invoke(IPC.interactionAnswerApproval, { subscriptionId: "sub-1", requestId: "r1", allow: true, scope });
    await Promise.resolve();
    expect(sent().method).toBe("interaction.answerApproval");
    expect(sent().params).toMatchObject({ subscription_id: "sub-1", request_id: "r1", allow: true, scope });
    reply({ resolved: true });
    await done;
  });

  it("refuses a scope it does not know, and sends nothing", async () => {
    const { invoke, child } = await registered();
    const before = child.written.length;
    await expect(
      invoke(IPC.interactionAnswerApproval, { subscriptionId: "sub-1", requestId: "r1", allow: true, scope: "forever" }),
    ).rejects.toThrow();
    expect(child.written).toHaveLength(before);
  });

  it("takes the grant back through its own method, with a mutation id", async () => {
    const { invoke, sent, reply } = await registered();
    const done = invoke(IPC.interactionRevokeFileChangeGrant, { subscriptionId: "sub-1" });
    await Promise.resolve();
    expect(sent().method).toBe("interaction.revokeFileChangeGrant");
    expect(sent().params.subscription_id).toBe("sub-1");
    expect(sent().params.mutation_id).toMatch(/^mut-/);
    reply({ subscription_id: "sub-1", file_changes_granted: false });
    await expect(done).resolves.toEqual({ subscription_id: "sub-1", file_changes_granted: false });
  });

  it.each([
    ["continuesSubscriptionId", { continuesSubscriptionId: "sub-1" }, "sub-1"],
    ["continues_subscription_id", { continues_subscription_id: "sub-1" }, "sub-1"],
    ["nothing", {}, undefined],
    ["a value that is no id", { continuesSubscriptionId: 7 }, undefined],
  ])("names the subscription a resume follows on from: %s", async (_name, named, expected) => {
    const { invoke, sent, reply } = await registered();
    const done = invoke(IPC.sessionResumeInteractive, { sessionId: "s-1", workspaceId: "w1", ...named });
    await Promise.resolve();
    expect(sent().method).toBe("session.resumeInteractive");
    expect(sent().params).toMatchObject({ session_id: "s-1", workspace_id: "w1" });
    expect(sent().params.continues_subscription_id).toBe(expected);
    const resumed = { session_id: "s-1", subscription_id: "sub-2", file_changes_granted: true };
    reply(resumed);
    await expect(done).resolves.toEqual(resumed);
  });

  it("is exposed by the preload, with the scope of an answer", async () => {
    await import("../preload");
    const api = electron.exposed.loopplaneDesktop as {
      interaction: {
        answerApproval(subscription: string, request: string, decision: { allow: boolean; scope?: string }): unknown;
        revokeFileChangeGrant(subscription: string): unknown;
      };
    };
    api.interaction.answerApproval("sub-1", "r1", { allow: true, scope: "session" });
    expect(electron.invoke).toHaveBeenLastCalledWith(IPC.interactionAnswerApproval, {
      subscriptionId: "sub-1",
      requestId: "r1",
      allow: true,
      scope: "session",
    });
    api.interaction.revokeFileChangeGrant("sub-1");
    expect(electron.invoke).toHaveBeenLastCalledWith(IPC.interactionRevokeFileChangeGrant, { subscriptionId: "sub-1" });
  });
});

describe("taking the grant back when the renderer reloads", () => {
  function notifier(child: Awaited<ReturnType<typeof registered>>["child"]) {
    let seq = 0;
    return (method: string, subscription: string, extra: Record<string, unknown>) => {
      seq += 1;
      child.emitStdout(
        JSON.stringify({
          jsonrpc: "2.0",
          method,
          params: { notification_seq: seq, subscription_id: subscription, session_id: `s-${subscription}`, ...extra },
        }),
      );
    };
  }
  const requests = (written: string[]) =>
    written.map((line) => JSON.parse(line) as { id: string; method: string; params: Record<string, unknown> });

  it("asks for each open conversation, with a run going or over, and for no closed one", async () => {
    const { child, rpc } = await registered();
    const notify = notifier(child);
    const closed = { reason: "released", history_readable: true };
    const over = { reason: "natural-completion", turns: 1 };
    notify("runtime.event", "running", { event: { type: "approval-resolved" } });
    notify("runtime.outcome", "over", over);
    notify("runtime.outcome", "closed", over);
    notify("runtime.subscriptionClosed", "closed", closed);
    const before = child.written.length;

    const done = rpc.revokeFileChangeGrants();
    await Promise.resolve();
    const sent = requests(child.written.slice(before));
    expect(sent.map((request) => [request.method, request.params.subscription_id])).toEqual([
      ["interaction.revokeFileChangeGrant", "running"],
      ["interaction.revokeFileChangeGrant", "over"],
    ]);
    for (const request of sent) expect(request.params.mutation_id).toMatch(/^mut-/);
    for (const { id } of sent) child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id, result: {} }));
    await done;
    expect(rpc.connectionState).toBe("ready");
  });

  it("asks for a conversation that a follow-up just opened, before its first event", async () => {
    const { child, rpc } = await registered();
    const notify = notifier(child);
    notify("runtime.event", "sub-1", { event: { type: "approval-resolved" } });
    const reopened = rpc.request("session.resumeInteractive", { continues_subscription_id: "sub-1" });
    notify("runtime.subscriptionClosed", "sub-1", { reason: "released", history_readable: true });
    const { id } = requests(child.written.slice(-1))[0]!;
    child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id, result: { session_id: "s", subscription_id: "sub-2", file_changes_granted: true } }));
    await reopened;
    const before = child.written.length;

    const done = rpc.revokeFileChangeGrants();
    await Promise.resolve();
    const sent = requests(child.written.slice(before));
    expect(sent.map((request) => [request.method, request.params.subscription_id])).toEqual([
      ["interaction.revokeFileChangeGrant", "sub-2"],
    ]);
    for (const request of sent) child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id: request.id, result: {} }));
    await done;

    // The reply made it known; its events and its end are still taken as before.
    notify("runtime.event", "sub-2", { event: { type: "run-started" } });
    notify("runtime.outcome", "sub-2", { reason: "natural-completion", turns: 1 });
    notify("runtime.subscriptionClosed", "sub-2", { reason: "released", history_readable: true });
    expect(rpc.connectionState).toBe("ready");
  });

  it("leaves a conversation closed that ended together with the reply that opened it", async () => {
    const { child, rpc } = await registered();
    const opened = rpc.request("session.createInteractive", {});
    const { id } = requests(child.written.slice(-1))[0]!;
    child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id, result: { session_id: "s", subscription_id: "sub-1" } }));
    notifier(child)("runtime.subscriptionClosed", "sub-1", { reason: "released", history_readable: true });
    await opened;
    const before = child.written.length;
    await rpc.revokeFileChangeGrants();
    expect(child.written).toHaveLength(before);
  });

  it("does not fail when the sidecar refuses, and sends nothing once it is gone", async () => {
    const { child, rpc, sent } = await registered();
    notifier(child)("runtime.event", "running", { event: { type: "approval-resolved" } });
    const refused = rpc.revokeFileChangeGrants();
    await Promise.resolve();
    child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id: sent().id, error: { code: -32002, message: "Not found" } }));
    await expect(refused).resolves.toBeUndefined();

    child.emitExit(1);
    const before = child.written.length;
    await expect(rpc.revokeFileChangeGrants()).resolves.toBeUndefined();
    expect(child.written).toHaveLength(before);
  });
});
