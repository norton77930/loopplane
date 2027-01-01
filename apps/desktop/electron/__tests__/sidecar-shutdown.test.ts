/**
 * Sidecar shutdown after a connection failure: a failed child is still killed on
 * quit, and a failure inside the drain window settles shutdown() (no hang).
 */

import { describe, expect, it } from "vitest";

import { createChildProcessDouble, desktopInitializeResult } from "./helpers";
import { SidecarRpcClient } from "../sidecar-rpc";

type Timer = { fn: () => void; ms: number };

/** Ready client whose timers never fire on their own. */
async function readyRpc(child: ReturnType<typeof createChildProcessDouble>) {
  const timers: Timer[] = [];
  const rpc = new SidecarRpcClient({
    child,
    shutdownTimeoutMs: 5_000,
    schedule: (fn, ms) => {
      timers.push({ fn, ms });
      return timers.length;
    },
    cancelSchedule: () => undefined,
  });
  const startP = rpc.start();
  await Promise.resolve();
  const initReq = JSON.parse(child.written[0]!.trim()) as { id: string };
  child.emitStdout(
    JSON.stringify({ jsonrpc: "2.0", id: initReq.id, result: desktopInitializeResult() }),
  );
  await startP;
  return { rpc, timers };
}

async function settles(promise: Promise<unknown>): Promise<boolean> {
  return Promise.race([
    promise.then(() => true),
    new Promise<boolean>((resolve) => setTimeout(() => resolve(false), 20)),
  ]);
}

describe("SidecarRpcClient when a write to the child fails", () => {
  it("fails the pending request and the connection, once", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);
    const pending = rpc.request("session.list");

    child.emitStdinError(new Error("write EPIPE"));

    await expect(pending).rejects.toMatchObject({ connectionState: "failed" });
    expect(rpc.connectionState).toBe("failed");
    child.emitExit(1);
    expect(rpc.failureReason).toBe("stdin_error");
  });
});

describe("SidecarRpcClient shutdown after failure", () => {
  it("kills a child left alive by a protocol failure when shutdown runs", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);

    child.emitStdout("not json");
    expect(rpc.connectionState).toBe("failed");
    expect(child.killed).toBe(false);

    await rpc.shutdown();
    expect(child.killed).toBe(true);
  });

  it("kills a child left alive by an oversized frame when shutdown runs", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);

    child.emitStdout("x".repeat(9 * 1024 * 1024));
    expect(rpc.connectionState).toBe("failed");

    await rpc.shutdown();
    expect(child.killed).toBe(true);
  });

  it("stays harmless when the failed child has already exited", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);
    child.emitExit(1);
    expect(rpc.connectionState).toBe("failed");
    child.kill = () => {
      throw new Error("ESRCH");
    };

    await expect(rpc.shutdown()).resolves.toBeUndefined();
  });

  it("settles shutdown and kills the child when a protocol failure hits the drain window", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);

    const shutP = rpc.shutdown();
    const again = rpc.shutdown();
    await Promise.resolve();
    expect(rpc.connectionState).toBe("draining");

    child.emitStdout("not json");

    expect(await settles(shutP)).toBe(true);
    expect(await settles(again)).toBe(true);
    expect(child.killed).toBe(true);
  });

  it("settles shutdown and kills the child when the child errors during drain", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);

    const shutP = rpc.shutdown();
    await Promise.resolve();
    child.emitError(new Error("EPIPE"));

    expect(await settles(shutP)).toBe(true);
    expect(child.killed).toBe(true);
  });

  it("leaves a child that closed its input while draining to end by itself", async () => {
    const child = createChildProcessDouble();
    const { rpc } = await readyRpc(child);

    const shutP = rpc.shutdown();
    await Promise.resolve();
    child.emitStdinError(new Error("write EPIPE"));
    expect(child.killed).toBe(false);

    child.emitExit(0);
    await shutP;
    expect(rpc.connectionState).toBe("closed");
  });

  it("keeps the graceful window for a healthy child", async () => {
    const child = createChildProcessDouble();
    const { rpc, timers } = await readyRpc(child);

    const shutP = rpc.shutdown();
    await Promise.resolve();
    expect(child.killed).toBe(false);
    expect(timers.some((t) => t.ms === 5_000)).toBe(true);
    child.emitExit(0);
    await shutP;
    expect(child.killed).toBe(false);
    expect(rpc.connectionState).toBe("closed");
  });
});
