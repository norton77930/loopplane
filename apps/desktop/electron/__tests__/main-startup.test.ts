/**
 * Electron main start-up and restart of the local runtime (#57, #58).
 *
 * Drives the real `main.ts` with Electron, the child process and the sidecar's
 * neighbours replaced by doubles: a runtime that is slow to answer `initialize`
 * gets bounded fresh attempts instead of a quit at the first deadline, the
 * final failure names its cause, and a runtime that died after start can be
 * restarted from the window.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { packagedMenuTemplate } from "../app-menu";
import {
  createChildProcessDouble,
  desktopInitializeResult,
  type ChildProcessDouble,
} from "./helpers";

type Listener = (...args: unknown[]) => void;

type WindowDouble = {
  webContents: {
    id: number;
    sent: Array<{ channel: string; payload: unknown }>;
    emit: (event: string, details?: unknown) => void;
  };
};

type HandlerOptions = {
  rpc: { connectionState: string };
  restartRuntime?: () => Promise<{ ok: boolean }>;
  status: () => Promise<Record<string, unknown>>;
};

const h = vi.hoisted(() => ({
  children: [] as ChildProcessDouble[],
  makeChild: null as null | (() => ChildProcessDouble),
  showErrorBox: [] as Array<[string, string]>,
  quit: 0,
  windows: [] as WindowDouble[],
  handlerOptions: [] as HandlerOptions[],
  disposed: 0,
  packaged: false,
  menus: [] as unknown[],
  locale: "en-US",
  /** The stored provider setting; null after Settings > Remove. */
  provider: null as null | { provider: string; modelId: string },
  /** Set to hold the first load of the page back until it settles. */
  pageLoad: null as null | Promise<void>,
}));

vi.mock("node:child_process", () => ({
  spawn: () => {
    const child = h.makeChild!();
    h.children.push(child);
    return child;
  },
}));

vi.mock("electron", () => {
  class BrowserWindow {
    private destroyed = false;
    readonly webContents: {
      id: number;
      url: string;
      sent: Array<{ channel: string; payload: unknown }>;
      listeners: Map<string, Listener[]>;
      on: (event: string, cb: Listener) => void;
      once: (event: string, cb: Listener) => void;
      emit: (event: string, details?: unknown) => void;
      send: (channel: string, payload: unknown) => void;
      getURL: () => string;
      setWindowOpenHandler: () => void;
    };

    constructor() {
      const listeners = new Map<string, Listener[]>();
      const contents = {
        id: 1,
        url: "",
        sent: [] as Array<{ channel: string; payload: unknown }>,
        listeners,
        on(event: string, cb: Listener) {
          listeners.set(event, [...(listeners.get(event) ?? []), cb]);
        },
        once(event: string, cb: Listener) {
          const wrapped: Listener = (...args) => {
            listeners.set(
              event,
              (listeners.get(event) ?? []).filter((item) => item !== wrapped),
            );
            cb(...args);
          };
          contents.on(event, wrapped);
        },
        emit(event: string, details?: unknown) {
          for (const cb of [...(listeners.get(event) ?? [])]) cb(details);
        },
        send(channel: string, payload: unknown) {
          contents.sent.push({ channel, payload });
        },
        getURL: () => contents.url,
        setWindowOpenHandler: () => undefined,
      };
      this.webContents = contents;
      h.windows.push(this);
    }

    async loadFile(): Promise<void> {
      if (h.pageLoad) await h.pageLoad;
      this.webContents.url = "file:///app/dist/index.html";
      this.webContents.emit("did-finish-load");
    }

    show(): void {}

    on(): void {}

    isDestroyed(): boolean {
      return this.destroyed;
    }
  }

  return {
    app: {
      get isPackaged() {
        return h.packaged;
      },
      commandLine: { appendSwitch: () => undefined },
      whenReady: () => Promise.resolve(),
      getPath: () => "user-data",
      getAppPath: () => "app",
      getLocale: () => h.locale,
      quit: () => {
        h.quit += 1;
      },
      relaunch: () => undefined,
      on: () => undefined,
      setAccessibilitySupportEnabled: () => undefined,
    },
    BrowserWindow,
    dialog: {
      showErrorBox: (title: string, content: string) => {
        h.showErrorBox.push([title, content]);
      },
      showOpenDialog: async () => ({ canceled: true, filePaths: [] }),
      showSaveDialog: async () => ({ canceled: true }),
    },
    Menu: {
      buildFromTemplate: (template: unknown) => template,
      setApplicationMenu: (menu: unknown) => void h.menus.push(menu),
    },
    ipcMain: { handle: () => undefined, removeHandler: () => undefined },
    safeStorage: {},
    session: { defaultSession: {} },
    shell: { openExternal: async () => undefined },
  };
});

vi.mock("../ipc-handlers", () => ({
  registerDesktopIpcHandlers: (options: HandlerOptions) => {
    h.handlerOptions.push(options);
    return () => {
      h.disposed += 1;
    };
  },
}));

vi.mock("../provider-credentials", () => ({
  clearProviderConfig: () => undefined,
  nodeCredentialFileIo: () => ({}),
  providerSpawnEnv: () => ({}),
  publicProviderView: (config: unknown) => config,
  readProviderConfig: () => h.provider,
  writeProviderConfig: () => ({ ok: true }),
}));

vi.mock("../mcp-oauth-controller", () => ({
  McpOAuthController: class {
    restoreAll(): Promise<void> {
      return Promise.resolve();
    }
    syncAll(): Promise<void> {
      return Promise.resolve();
    }
  },
  McpMaterialSyncCoordinator: class {
    trigger(): void {}
    flush(): Promise<void> {
      return Promise.resolve();
    }
  },
  mcpNotificationMayRefresh: () => false,
}));

vi.mock("../mcp-oauth-flow", () => ({ runAuthorization: async () => ({}) }));

// A packaged run finds its bundled executable; `h.makeChild` says whether it starts.
vi.mock("../sidecar-spawn", () => ({ resolveSidecar: () => ({ command: "sidecar", args: [] }) }));

vi.mock("../window-security", () => ({
  installNavigationGuards: () => undefined,
  installDenyByDefaultPermissions: () => undefined,
}));

/** The handshake deadline main gives the first attempt in development. */
const ATTEMPT_DEADLINE_MS = 7_000;

function answerInitialize(child: ChildProcessDouble): void {
  const request = JSON.parse(child.written[0]!.trim()) as { id: string };
  child.emitStdout(
    JSON.stringify({ jsonrpc: "2.0", id: request.id, result: desktopInitializeResult() }),
  );
}

type StateParams = { state?: string; reason?: string; diagnostic?: string; recovery?: string };

function statusEvents(): StateParams[] {
  return h.windows.flatMap((window) =>
    window.webContents.sent
      .filter((item) => item.channel === "lp:app:statusEvent")
      .map((item) => (item.payload as { params: Record<string, string> }).params),
  );
}

async function loadMain(): Promise<void> {
  await import("../main");
  await vi.advanceTimersByTimeAsync(0);
}

async function startReady(): Promise<void> {
  await loadMain();
  answerInitialize(h.children.at(-1)!);
  await vi.advanceTimersByTimeAsync(0);
}

/** Main as `scripts/smoke-desktop-artifact.ps1` starts it. */
async function inPackagedSmoke(scenario: string, body: () => Promise<void>): Promise<void> {
  const { argv, env } = process;
  process.argv = [...argv, `--loopplane-packaged-smoke=${scenario}`];
  process.env = { ...env, LOOPPLANE_PACKAGED_SMOKE_PROFILE: "smoke-profile" };
  Object.assign(process, { resourcesPath: "resources" });
  h.packaged = true;
  try {
    await body();
  } finally {
    process.argv = argv;
    process.env = env;
  }
}

/** What the window's current page gets when it asks for the status. */
function appStatus(): Promise<Record<string, unknown>> {
  return h.handlerOptions.at(-1)!.status();
}

/** The window loads a new page; gives what main sent to that page alone. */
function reloadWindow(): StateParams[] {
  const { webContents } = h.windows[0]!;
  webContents.emit("did-start-navigation", { isMainFrame: true, isSameDocument: false });
  const before = statusEvents().length;
  webContents.emit("did-finish-load");
  return statusEvents().slice(before);
}

beforeEach(() => {
  vi.resetModules();
  vi.useFakeTimers();
  h.children = [];
  h.makeChild = () => createChildProcessDouble(4242 + h.children.length);
  h.showErrorBox = [];
  h.quit = 0;
  h.windows = [];
  h.handlerOptions = [];
  h.disposed = 0;
  h.packaged = false;
  h.menus = [];
  h.locale = "en-US";
  h.provider = null;
  h.pageLoad = null;
});

afterEach(() => {
  vi.useRealTimers();
});

describe("desktop main start-up of a slow local runtime (#57)", () => {
  it("starts the runtime again instead of quitting when the first handshake deadline passes", async () => {
    await loadMain();
    expect(h.children).toHaveLength(1);

    // A cold interpreter under load misses the first deadline.
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS);

    expect(h.showErrorBox).toEqual([]);
    expect(h.quit).toBe(0);
    expect(h.children).toHaveLength(2);
    expect(h.children[0]!.killed).toBe(true);

    answerInitialize(h.children[1]!);
    await vi.advanceTimersByTimeAsync(0);

    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
    // The window's handlers talk to the runtime that answered, not the one killed.
    expect(h.handlerOptions.at(-1)!.rpc.connectionState).toBe("ready");
    expect(h.showErrorBox).toEqual([]);
  });

  it("gives each further attempt more time, so a slow start is not cut off at the same point (#93)", async () => {
    await loadMain();
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS);
    expect(h.children).toHaveLength(2);

    await vi.advanceTimersByTimeAsync(14_999);
    expect(h.children).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(h.children).toHaveLength(3);

    await vi.advanceTimersByTimeAsync(29_999);
    expect(h.showErrorBox).toEqual([]);
    answerInitialize(h.children[2]!);
    await vi.advanceTimersByTimeAsync(0);

    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
    expect(h.quit).toBe(0);
  });

  it("gives a packaged smoke run one attempt, inside its ten seconds", async () => {
    await inPackagedSmoke("happy", async () => {
      await loadMain();
      h.windows[0]?.webContents.emit("did-finish-load");
      await vi.advanceTimersByTimeAsync(9_600);

      expect(h.children).toHaveLength(1);
      expect(statusEvents().at(-1)).toMatchObject({ state: "failed", reason: "timeout" });
    });
  });

  it("gives up after a bounded number of attempts and says the runtime did not start in time", async () => {
    await loadMain();

    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);

    expect(h.children).toHaveLength(3);
    expect(h.showErrorBox).toHaveLength(1);
    expect(h.showErrorBox[0]![1]).toMatch(/did not start in time/);
    expect(h.quit).toBe(1);
    expect(h.children.every((child) => child.killed)).toBe(true);
  });

  it("says the runtime stopped while starting when every attempt exits before answering", async () => {
    h.makeChild = () => {
      const child = createChildProcessDouble(4242 + h.children.length);
      queueMicrotask(() => child.emitExit(1));
      return child;
    };
    await loadMain();
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);

    expect(h.children).toHaveLength(3);
    expect(h.showErrorBox).toHaveLength(1);
    expect(h.showErrorBox[0]![1]).toMatch(/stopped while starting/);
  });

  it("starts the runtime again when the first request meets a pipe the runtime has closed", async () => {
    await loadMain();
    h.children[0]!.emitStdinError(new Error("write EPIPE"));
    h.children[0]!.emitExit(1);
    await vi.advanceTimersByTimeAsync(0);
    expect(h.children).toHaveLength(2);

    answerInitialize(h.children[1]!);
    await vi.advanceTimersByTimeAsync(0);
    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
    expect(h.showErrorBox).toEqual([]);
  });

  it("does not retry a runtime that answers with an incompatible protocol", async () => {
    await loadMain();
    const request = JSON.parse(h.children[0]!.written[0]!.trim()) as { id: string };
    h.children[0]!.emitStdout(
      JSON.stringify({
        jsonrpc: "2.0",
        id: request.id,
        result: { ...desktopInitializeResult(), protocol: { name: "other", major: 9, minor: 0 } },
      }),
    );
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);

    expect(h.children).toHaveLength(1);
    expect(h.showErrorBox).toEqual([["LoopPlane", "The local runtime is incompatible."]]);
  });
});

describe("desktop main restart of a runtime that stopped (#58)", () => {
  it("restarts the runtime from the window and rebinds the window to it", async () => {
    await loadMain();
    answerInitialize(h.children[0]!);
    await vi.advanceTimersByTimeAsync(0);
    expect(statusEvents().at(-1)).toEqual({ state: "ready" });

    // The runtime dies after it was ready.
    h.children[0]!.emitExit(1);
    expect(statusEvents().at(-1)).toEqual({ state: "failed", recovery: "restart_runtime" });

    const restart = h.handlerOptions.at(-1)!.restartRuntime;
    expect(restart).toBeTypeOf("function");
    const restarted = restart!();
    await vi.advanceTimersByTimeAsync(0);
    expect(h.children).toHaveLength(2);
    answerInitialize(h.children[1]!);
    await expect(restarted).resolves.toEqual({ ok: true });

    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
    expect(h.handlerOptions.at(-1)!.rpc.connectionState).toBe("ready");
    expect(h.showErrorBox).toEqual([]);
    expect(h.quit).toBe(0);
  });

  it("reports the cause in the window when the restart cannot bring the runtime back", async () => {
    await loadMain();
    answerInitialize(h.children[0]!);
    await vi.advanceTimersByTimeAsync(0);
    h.children[0]!.emitExit(1);

    const restarted = h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);

    await expect(restarted).resolves.toEqual({ ok: false });
    const last = statusEvents().at(-1)!;
    expect(last.state).toBe("failed");
    expect(last.recovery).toBe("restart_runtime");
    expect(last.diagnostic).toMatch(/did not start in time/);
    // The window stays open so the person can try again.
    expect(h.showErrorBox).toEqual([]);
    expect(h.quit).toBe(0);
  });

  it("reports the runtime lost once when a write to it fails before its exit is heard", async () => {
    await startReady();
    const before = statusEvents().length;

    h.children[0]!.emitStdinError(new Error("write EPIPE"));
    h.children[0]!.emitStdinError(new Error("write EPIPE"));
    h.children[0]!.emitExit(1);

    expect(statusEvents().slice(before)).toEqual([{ state: "failed", recovery: "restart_runtime" }]);
  });

  it("starts another attempt after a restart whose handshake the runtime refused", async () => {
    await startReady();
    h.children[0]!.emitExit(1);
    const refused = h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(0);
    const request = JSON.parse(h.children[1]!.written[0]!.trim()) as { id: string };
    h.children[1]!.emitStdout(
      JSON.stringify({ jsonrpc: "2.0", id: request.id, error: { code: -32603, message: "Internal error" } }),
    );
    await expect(refused).resolves.toEqual({ ok: false });
    expect(statusEvents().at(-1)).toMatchObject({ state: "failed", reason: "other", recovery: "restart_runtime" });

    const restarted = h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(0);
    expect(h.children).toHaveLength(3);
    // The one that refused does not stay behind, holding the profile.
    expect(h.children[1]!.killed).toBe(true);
    answerInitialize(h.children[2]!);
    await expect(restarted).resolves.toEqual({ ok: true });
    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
  });
});

describe("a page loaded after the local runtime stopped (#96)", () => {
  it("is told of the failure by event and by the status reply", async () => {
    await startReady();
    h.children[0]!.emitExit(1);
    const failure = { state: "failed", recovery: "restart_runtime" };

    expect(reloadWindow()).toEqual([failure]);
    expect(await appStatus()).toMatchObject({ ready: false, failure });
  });

  it("is told the cause of a restart that failed, exactly as the page before it", async () => {
    await startReady();
    h.children[0]!.emitExit(1);
    void h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);
    const failure = statusEvents().at(-1)!;
    expect(failure.diagnostic).toMatch(/did not start in time/);

    expect(reloadWindow()).toEqual([failure]);
    expect(await appStatus()).toMatchObject({ ready: false, failure });
  });

  it.each([
    ["comes up", (child: ChildProcessDouble) => answerInitialize(child), "ready"],
    [
      "does not come up",
      (child: ChildProcessDouble) => {
        const request = JSON.parse(child.written[0]!.trim()) as { id: string };
        child.emitStdout(JSON.stringify({ jsonrpc: "2.0", id: request.id, result: {} }));
      },
      "failed",
    ],
  ])("says starting while a restart is under way, then that it %s", async (_what, finish, state) => {
    await startReady();
    h.children[0]!.emitExit(1);
    void h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(0);
    expect(h.children).toHaveLength(2);

    expect(reloadWindow()).toEqual([{ state: "starting" }]);
    const status = await appStatus();
    expect(status).toMatchObject({ ready: false });
    expect(status).not.toHaveProperty("failure");

    finish(h.children[1]!);
    await vi.advanceTimersByTimeAsync(0);
    const said = statusEvents().at(-1)!;
    expect(said).toMatchObject({ state });
    expect(reloadWindow()).toEqual([said]);
    expect("failure" in (await appStatus())).toBe(state === "failed");
  });

  it("is not told ready when the runtime stopped before the first page had loaded", async () => {
    let loaded!: () => void;
    h.pageLoad = new Promise((resolve) => {
      loaded = resolve;
    });
    await startReady();
    h.children[0]!.emitExit(1);

    loaded();
    await vi.advanceTimersByTimeAsync(0);

    expect(statusEvents().map((params) => params.state)).not.toContain("ready");
    expect(statusEvents().at(-1)).toEqual({ state: "failed", recovery: "restart_runtime" });
    expect(h.showErrorBox).toEqual([]);

    // The window can still bring it back.
    const restarted = h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(0);
    answerInitialize(h.children[1]!);
    await expect(restarted).resolves.toEqual({ ok: true });
    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
  });
});

describe("whether the running runtime was started with a provider (#96)", () => {
  it("stays true after Remove and a reload, until a restart without one", async () => {
    h.provider = { provider: "anthropic", modelId: "secret-model" };
    await startReady();
    expect(await appStatus()).toEqual({ ready: true, startedWithProvider: true });

    h.provider = null;
    expect(await appStatus()).toMatchObject({ startedWithProvider: true });
    reloadWindow();
    expect(await appStatus()).toMatchObject({ startedWithProvider: true });

    h.children[0]!.emitExit(1);
    void h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(0);
    answerInitialize(h.children[1]!);
    await vi.advanceTimersByTimeAsync(0);
    expect(await appStatus()).toEqual({ ready: true, startedWithProvider: false });
  });

  it("is false in a packaged smoke run, which stays on its scripted model", async () => {
    h.provider = { provider: "anthropic", modelId: "secret-model" };
    await inPackagedSmoke("happy", async () => {
      await loadMain();
      await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS / 2);
      answerInitialize(h.children[0]!);
      await vi.advanceTimersByTimeAsync(0);
      expect(await appStatus()).toEqual({ ready: true, startedWithProvider: false });
    });
  });
});

describe("why the local runtime did not come up, in words the window can translate (#96)", () => {
  const spawnFails = () => {
    throw new Error("spawn EACCES");
  };
  const exitsAtOnce = () => {
    const child = createChildProcessDouble(4242 + h.children.length);
    queueMicrotask(() => child.emitExit(1));
    return child;
  };

  it.each([
    [
      "timeout",
      null,
      "The local runtime is unavailable: it did not start in time. This can happen while the computer is busy.",
    ],
    ["exited", exitsAtOnce, "The local runtime is unavailable: it stopped while starting."],
    ["spawn", spawnFails, "The local runtime is unavailable: it could not be started."],
  ])("sends the reason %s beside the English text", async (reason, makeChild, diagnostic) => {
    await startReady();
    h.children[0]!.emitExit(1);
    if (makeChild) h.makeChild = makeChild;
    void h.handlerOptions.at(-1)!.restartRuntime!();
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);

    expect(statusEvents().at(-1)).toEqual({
      state: "failed",
      reason,
      diagnostic,
      recovery: "restart_runtime",
    });
  });

  it("sends the reason incompatible, and keeps it for a reloaded page, in a packaged smoke run", async () => {
    await inPackagedSmoke("incompatible-sidecar", async () => {
      await loadMain();
      await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS / 2);
      const request = JSON.parse(h.children[0]!.written[0]!.trim()) as { id: string };
      h.children[0]!.emitStdout(
        JSON.stringify({
          jsonrpc: "2.0",
          id: request.id,
          result: { ...desktopInitializeResult(), protocol: { name: "other", major: 9, minor: 0 } },
        }),
      );
      await vi.advanceTimersByTimeAsync(0);
      const failure = {
        state: "failed",
        reason: "incompatible",
        diagnostic: "The local runtime is incompatible.",
        recovery: "restart_runtime",
      };
      expect(statusEvents().at(-1)).toEqual(failure);
      expect(reloadWindow()).toEqual([failure]);
    });
  });

  it("sends the reason reinstall when the bundled runtime cannot be started at all", async () => {
    h.makeChild = spawnFails;
    await inPackagedSmoke("missing-sidecar", async () => {
      await loadMain();
      expect(statusEvents()).toEqual([
        {
          state: "failed",
          reason: "reinstall",
          diagnostic: "The bundled sidecar could not be started. Reinstall LoopPlane.",
          recovery: "reinstall_application",
        },
      ]);
    });
  });

  it.each([
    ["en-US", "The local runtime is unavailable: it stopped while starting."],
    ["zh-CN", "The local runtime is unavailable: it stopped while starting."],
    ["zh-TW", "本機執行環境無法使用:它在啟動時停止了。"],
    ["zh-HK", "本機執行環境無法使用:它在啟動時停止了。"],
    ["zh-Hant-TW", "本機執行環境無法使用:它在啟動時停止了。"],
  ])("words the error box for a computer set to %s", async (locale, text) => {
    h.locale = locale;
    h.makeChild = exitsAtOnce;
    await loadMain();
    await vi.advanceTimersByTimeAsync(ATTEMPT_DEADLINE_MS * 10);

    expect(h.showErrorBox).toEqual([["LoopPlane", text]]);
  });

  it.each([
    ["en-US", "The bundled sidecar executable is missing; the installation may be corrupt."],
    ["zh-TW", "找不到內附的本機執行環境,安裝可能已損毀。"],
  ])("words the box for a missing bundled runtime in %s", async (locale, text) => {
    h.locale = locale;
    h.makeChild = spawnFails;
    await loadMain();

    expect(h.showErrorBox).toEqual([["LoopPlane", text]]);
    expect(h.quit).toBe(1);
  });
});

describe("the menu of the app (#180)", () => {
  it("is Electron's own in development, and one without a reload in a packaged app", async () => {
    await loadMain();
    expect(h.menus).toEqual([]);

    vi.resetModules();
    Object.assign(process, { resourcesPath: "resources" });
    h.packaged = true;
    await loadMain();
    expect(h.menus).toEqual([packagedMenuTemplate(process.platform)]);
  });
});

describe("desktop main when the renderer reloads (ADR 0031 D7, #180)", () => {
  it.each([
    ["a link inside the page", { isMainFrame: true, isSameDocument: true }],
    ["a frame inside the page", { isMainFrame: false, isSameDocument: false }],
  ])("does not take %s for a reload", async (_what, details) => {
    await loadMain();
    const child = h.children[0]!;
    answerInitialize(child);
    await vi.advanceTimersByTimeAsync(0);
    child.emitStdout(
      JSON.stringify({
        jsonrpc: "2.0",
        method: "runtime.event",
        params: { notification_seq: 1, subscription_id: "sub-1", session_id: "session-1", event: {} },
      }),
    );
    const before = child.written.length;

    h.windows[0]!.webContents.emit("did-start-navigation", details);
    await vi.advanceTimersByTimeAsync(0);
    expect(child.written).toHaveLength(before);
    expect(h.disposed).toBe(0);
  });

  it("takes the file-change grant back, lets the conversation go, and binds the new page as before", async () => {
    await loadMain();
    const child = h.children[0]!;
    answerInitialize(child);
    await vi.advanceTimersByTimeAsync(0);
    child.emitStdout(
      JSON.stringify({
        jsonrpc: "2.0",
        method: "runtime.event",
        params: {
          notification_seq: 1,
          subscription_id: "sub-1",
          session_id: "session-1",
          event: { type: "approval-resolved" },
        },
      }),
    );
    const { webContents } = h.windows[0]!;
    const bound = h.handlerOptions.length;
    const before = child.written.length;

    webContents.emit("did-start-navigation", { isMainFrame: true, isSameDocument: false });
    await vi.advanceTimersByTimeAsync(0);
    const sent = child.written.slice(before).map((line) => JSON.parse(line) as Record<string, unknown>);
    expect(sent).toMatchObject([
      { method: "interaction.revokeFileChangeGrant", params: { subscription_id: "sub-1" } },
      { method: "session.releaseInteractive", params: { subscription_id: "sub-1" } },
    ]);
    expect(h.disposed).toBe(1);

    // The sidecar has not answered: the reload does not wait for it.
    webContents.emit("did-finish-load");
    expect(h.handlerOptions).toHaveLength(bound + 1);
    expect(statusEvents().at(-1)).toEqual({ state: "ready" });
  });
});
