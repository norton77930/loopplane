// Electron main: secure window + SidecarRpcClient supervisor + typed IPC (078 T027–T032).

import { spawn, type ChildProcessByStdio } from "node:child_process";
import { dirname, join } from "node:path";
import type { Readable, Writable } from "node:stream";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  Menu,
  safeStorage,
  session,
  shell,
} from "electron";

import { packagedMenuTemplate } from "./app-menu";
import { registerDesktopIpcHandlers } from "./ipc-handlers";
import {
  McpMaterialSyncCoordinator,
  McpOAuthController,
  mcpNotificationMayRefresh,
} from "./mcp-oauth-controller";
import { runAuthorization } from "./mcp-oauth-flow";
import {
  clearProviderConfig,
  nodeCredentialFileIo,
  providerSpawnEnv,
  publicProviderView,
  readProviderConfig,
  writeProviderConfig,
  type VaultDeps,
} from "./provider-credentials";
import {
  ERROR_BOX_TEXT,
  mainLanguage,
  RUNTIME_FAILURE_TEXT,
  type MainLanguage,
  type RuntimeFailureReason,
  type SidecarStartCause,
} from "./runtime-wording";
import { SidecarRpcClient } from "./sidecar-rpc";
import { resolveSidecar, type SidecarSpawn } from "./sidecar-spawn";
import {
  installDenyByDefaultPermissions,
  installNavigationGuards,
} from "./window-security";

type SidecarChildProcess = ChildProcessByStdio<Writable, Readable, null>;

/** A `runtime.state` failure as the window gets it. `diagnostic` is always English. */
type RuntimeFailure = {
  state: "failed";
  reason?: RuntimeFailureReason;
  diagnostic?: string;
  recovery: "restart_runtime";
};

type RuntimeState = RuntimeFailure | { state: "starting" } | { state: "ready" };

type WindowRuntime = {
  window: BrowserWindow | null;
  /** The current sidecar; a start-up retry or a restart replaces it and `rpc`. */
  child: SidecarChildProcess;
  rpc: SidecarRpcClient;
  disposeHandlers: (() => void) | null;
  /** Re-register the window's handlers against the current sidecar. */
  rebindHandlers: (() => void) | null;
  started: boolean;
  /**
   * The failure last reported for the current sidecar, for a page loaded after it (#96). None
   * once a restart begins or the sidecar is ready.
   */
  failure: RuntimeFailure | null;
  shuttingDown: boolean;
  shutdownPromise: Promise<void> | null;
  flushBeforeShutdown: (() => Promise<void>) | null;
};

type PackagedSmokeScenario =
  | "happy"
  | "missing-sidecar"
  | "corrupt-sidecar"
  | "incompatible-sidecar";

type PackagedSmokeOptions = {
  scenario: PackagedSmokeScenario;
  profileRoot: string;
};

const PACKAGED_SMOKE_ARGUMENT = "--loopplane-packaged-smoke=";
const PACKAGED_SMOKE_SCENARIOS = new Set<PackagedSmokeScenario>([
  "happy",
  "missing-sidecar",
  "corrupt-sidecar",
  "incompatible-sidecar",
]);
const SIDECAR_WARMUP_MS = 2_500;
// The quit path waits at most this long for the MCP material flush. The sidecar
// answers frames in order, so while any run is in flight (not only one waiting
// for approval) the sync queues behind its submit. Past this deadline the queued
// sync is abandoned: the quit proceeds to rpc.shutdown(), which rejects the
// pending mcp.list before system.shutdown goes out, and then its kill timer.
const SHUTDOWN_FLUSH_DEADLINE_MS = 2_000;
// The handshake deadline of each attempt. A cold interpreter on a busy machine can
// miss the first one, so a missed handshake, or a sidecar that exits before
// answering, gets a fresh process (#57). That process starts from nothing, so each
// attempt gets more time: with the same time a machine that stays busy misses every
// one of them (#93: the answer took up to 10 s with two cores shared by four busy
// programs).
const SIDECAR_INIT_TIMEOUTS_MS = [7_000, 15_000, 30_000] as const;
// How long a replaced sidecar may take to exit before the next one starts: the
// next one must not meet the profile ownership lock still held.
const SIDECAR_EXIT_WAIT_MS = 5_000;

class SidecarStartError extends Error {
  constructor(readonly reason: SidecarStartCause) {
    super(`sidecar start failed: ${reason}`);
    this.name = "SidecarStartError";
  }
}

function sidecarStartCause(
  error: unknown,
  rpc: SidecarRpcClient,
): SidecarStartCause {
  if (
    error instanceof Error &&
    "public" in error &&
    (error as { public?: { category?: string } }).public?.category ===
      "incompatible_protocol"
  ) {
    return "incompatible";
  }
  switch (rpc.failureReason) {
    case "init_timeout":
      return "timeout";
    case "child_exit":
    case "child_error":
    case "stdin_error":
    case "stdout_eof":
      return "exited";
    default:
      return "other";
  }
}

function startFailure(reason: RuntimeFailureReason): RuntimeFailure {
  return {
    state: "failed",
    reason,
    diagnostic: RUNTIME_FAILURE_TEXT[reason].en,
    recovery: "restart_runtime",
  };
}

function startFailureReason(error: unknown): SidecarStartCause {
  return error instanceof SidecarStartError ? error.reason : "other";
}

/** A native error box in the language of the computer; the window's own choice is not known here. */
function showErrorBox(text: Record<MainLanguage, string>): void {
  dialog.showErrorBox("LoopPlane", text[mainLanguage(app.getLocale())]);
}

/** Kill a sidecar that is being replaced and wait, bounded, until it has exited. */
async function discardSidecar(child: SidecarChildProcess): Promise<void> {
  if (typeof child.exitCode === "number" || typeof child.signalCode === "string") {
    return;
  }
  await new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, SIDECAR_EXIT_WAIT_MS);
    child.on("exit", () => {
      clearTimeout(timer);
      resolve();
    });
    try {
      child.kill();
    } catch {
      clearTimeout(timer);
      resolve();
    }
  });
}

async function waitForSidecarWarmup(spawnedAt: number): Promise<void> {
  if (!app.isPackaged) return;
  const remaining = SIDECAR_WARMUP_MS - (Date.now() - spawnedAt);
  if (remaining <= 0) return;
  await new Promise<void>((resolve) => setTimeout(resolve, remaining));
}

function packagedSmokeOptions(): PackagedSmokeOptions | null {
  const argument = process.argv.find((value) =>
    value.startsWith(PACKAGED_SMOKE_ARGUMENT),
  );
  if (!argument) return null;
  if (!app.isPackaged) {
    throw new Error("packaged_smoke_requires_packaged_app");
  }
  const scenario = argument.slice(PACKAGED_SMOKE_ARGUMENT.length);
  if (!PACKAGED_SMOKE_SCENARIOS.has(scenario as PackagedSmokeScenario)) {
    throw new Error("packaged_smoke_scenario_invalid");
  }
  const profileRoot = process.env.LOOPPLANE_PACKAGED_SMOKE_PROFILE;
  if (!profileRoot) {
    throw new Error("packaged_smoke_profile_required");
  }
  return {
    scenario: scenario as PackagedSmokeScenario,
    profileRoot,
  };
}

const packagedSmokeRequested = process.argv.some((value) =>
  value.startsWith(PACKAGED_SMOKE_ARGUMENT),
);
if (app.isPackaged && packagedSmokeRequested) {
  app.commandLine.appendSwitch("enable-features", "UiaProvider");
}

let active: WindowRuntime | null = null;
let diagnosticWindow: BrowserWindow | null = null;
/**
 * Whether the sidecar spawned last got a model provider. The stored setting can change while it
 * runs, and it keeps the provider it was started with until it is restarted (#96).
 */
let startedWithProvider = false;

async function teardownRuntime(
  runtime: WindowRuntime,
  { force = false }: { force?: boolean } = {},
): Promise<void> {
  runtime.shutdownPromise ??= (async () => {
    runtime.disposeHandlers?.();
    runtime.disposeHandlers = null;
    if (!force) await runtime.flushBeforeShutdown?.();
    runtime.shuttingDown = true;
    try {
      if (runtime.started && !force) {
        await runtime.rpc.shutdown();
      } else {
        try {
          runtime.child.kill();
        } catch {
          /* ignore */
        }
      }
    } catch {
      try {
        runtime.child.kill();
      } catch {
        /* ignore */
      }
    }
  })();
  await runtime.shutdownPromise;
}

/**
 * The credential vault's Electron-provided inputs. Built per call because
 * `app.getPath` is only meaningful once the app is ready.
 */
function vaultDeps(): VaultDeps {
  return {
    vault: safeStorage,
    io: nodeCredentialFileIo(),
    userDataDir: app.getPath("userData"),
  };
}

/**
 * Start one sidecar process. Throws when the executable cannot be resolved or
 * spawned: spawn() throws synchronously on Windows when the bundled executable
 * is present but not loadable, so a corrupt sidecar has to reach the same
 * visible diagnostic instead of escaping as an unhandled main-process error.
 */
function spawnSidecar(smoke: PackagedSmokeOptions | null): SidecarChildProcess {
  const spawnSpec: SidecarSpawn = resolveSidecar({
    packaged: app.isPackaged,
    platform: process.platform,
    resourcesPath: process.resourcesPath,
    devDir: fileURLToPath(new URL("../sidecar", import.meta.url)),
  });
  let child: SidecarChildProcess;
  child = spawn(spawnSpec.command, spawnSpec.args, {
    stdio: ["pipe", "pipe", "inherit"],
    env: {
      ...process.env,
      // The in-app provider setting, decrypted here and handed to the sidecar
      // for this process only. A packaged smoke run stays on its scripted
      // model, so it never reads a real credential.
      ...(smoke ? {} : providerSpawnEnv(readProviderConfig(vaultDeps()))),
      LOOPPLANE_PROFILE_ROOT:
        smoke?.profileRoot ??
        (app.isPackaged
          ? join(app.getPath("userData"), "profile")
          : process.env.LOOPPLANE_PROFILE_ROOT ??
            join(app.getPath("userData"), "profile")),
      LOOPPLANE_PACKAGED_SMOKE_SCENARIO: smoke?.scenario,
    },
  });
  startedWithProvider =
    smoke === null &&
    publicProviderView(readProviderConfig(vaultDeps()), process.env) !== null;
  return child;
}

function createWindow(
  smoke: PackagedSmokeOptions | null,
  rendererReady: Promise<void> = Promise.resolve(),
): void {
  const entryPath = app.isPackaged
    ? join(app.getAppPath(), "dist", "index.html")
    : // Not `new URL("../dist/index.html", import.meta.url)`: Vite's library
      // build treats that as an asset reference and inlines the file as a
      // `data:text/html` URL, which `fileURLToPath` rejects, so no window opened.
      join(dirname(fileURLToPath(import.meta.url)), "..", "dist", "index.html");
  const entryUrl = pathToFileURL(entryPath).href;
  let spawnedAt: number;
  let child: SidecarChildProcess;
  try {
    spawnedAt = Date.now();
    child = spawnSidecar(smoke);
  } catch {
    void rendererReady.then(() => {
      if (smoke) {
        const window = new BrowserWindow({
          width: 1000,
          height: 700,
          webPreferences: {
            contextIsolation: true,
            nodeIntegration: false,
            preload: fileURLToPath(new URL("./preload.cjs", import.meta.url)),
            sandbox: true,
          },
        });
        diagnosticWindow = window;
        window.on("closed", () => {
          if (diagnosticWindow === window) diagnosticWindow = null;
        });
        installNavigationGuards(
          {
            webContents: {
              onWillNavigate(listener) {
                window.webContents.on("will-navigate", listener);
              },
              setWindowOpenHandler(handler) {
                window.webContents.setWindowOpenHandler(handler);
              },
              getURL() {
                return window.webContents.getURL();
              },
            },
          },
          { entryUrl },
        );
        installDenyByDefaultPermissions(session.defaultSession);
        window.webContents.once("did-finish-load", () => {
          if (window.isDestroyed()) return;
          window.webContents.send("lp:app:statusEvent", {
            method: "runtime.state",
            params: { ...startFailure("reinstall"), recovery: "reinstall_application" },
          });
        });
        void window.loadFile(entryPath);
        return;
      }
      showErrorBox(ERROR_BOX_TEXT.sidecarMissing);
      app.quit();
    });
    return;
  }

  if (!child.stdin || !child.stdout) {
    void rendererReady.then(() => {
      showErrorBox(ERROR_BOX_TEXT.sidecarStdio);
      app.quit();
    });
    return;
  }

  const runtime: WindowRuntime = {
    window: null,
    child,
    rpc: null as unknown as SidecarRpcClient,
    disposeHandlers: null,
    rebindHandlers: null,
    started: false,
    failure: null,
    shuttingDown: false,
    shutdownPromise: null,
    flushBeforeShutdown: null,
  };

  let mcpOAuth: McpOAuthController | null = null;
  let materialSync: McpMaterialSyncCoordinator | null = null;
  const syncMcpMaterial = (): void => {
    if (mcpOAuth === null || materialSync === null || runtime.shuttingDown) return;
    materialSync.trigger();
  };

  const sendRuntimeState = (params: RuntimeState): void => {
    runtime.failure = params.state === "failed" ? params : null;
    const window = runtime.window;
    if (!window || window.isDestroyed()) return;
    window.webContents.send("lp:app:statusEvent", {
      method: "runtime.state",
      params,
    });
  };

  /**
   * Tell the page how the runtime is now. It can have stopped before the page was there to hear
   * of it, so what main reported last counts, not what the caller was waiting for (#96).
   */
  const sendCurrentState = ({ reloaded }: { reloaded: boolean }): void => {
    if (runtime.failure !== null) {
      sendRuntimeState(runtime.failure);
    } else if (runtime.rpc.connectionState === "ready") {
      sendRuntimeState({ state: "ready" });
    } else if (reloaded) {
      // Its status request may have met no handler, which reads as unavailable.
      sendRuntimeState({ state: "starting" });
    }
  };

  // One sidecar process and its client. A start-up retry and a restart each
  // attach a fresh pair; callbacks from a replaced client are dropped.
  const attachSidecar = (next: SidecarChildProcess, initTimeoutMs: number): SidecarRpcClient => {
    let reachedReady = false;
    const rpc: SidecarRpcClient = new SidecarRpcClient({
      // A cold packaged start unpacks the frozen sidecar before it can answer
      // initialize; the default 5s deadline plus the warmup expires first and
      // reports a healthy runtime as unavailable. Failure scenarios never reach
      // this timer: missing/corrupt fail at spawn and incompatible answers at once.
      initTimeoutMs,
      child: {
        stdin: next.stdin,
        stdout: next.stdout,
        on: (event, cb) => {
          next.on(event, cb);
        },
        kill: (signal) => {
          next.kill(signal as NodeJS.Signals | undefined);
        },
        get killed() {
          return next.killed;
        },
      },
      onNotification: (method, params) => {
        if (runtime.rpc !== rpc || runtime.shuttingDown) return;
        if (mcpNotificationMayRefresh(method, params)) syncMcpMaterial();
        const window = runtime.window;
        if (!window || window.isDestroyed()) return;
        // Never start new durable work during shutdown; route only exact V1 methods.
        if (
          method === "runtime.event" ||
          method === "runtime.outcome" ||
          method === "runtime.subscriptionClosed"
        ) {
          window.webContents.send("lp:interaction:event", { method, params });
          return;
        }
        if (method === "runtime.state") {
          window.webContents.send("lp:app:statusEvent", { method, params });
        }
      },
      onStateChange: (state) => {
        if (state === "ready") reachedReady = true;
        // A failure before the handshake belongs to the start-up attempt, which
        // retries or reports it with its cause; only a runtime that was ready
        // is reported lost here, and the window offers to restart it.
        if (
          state === "failed" &&
          reachedReady &&
          runtime.rpc === rpc &&
          !runtime.shuttingDown
        ) {
          sendRuntimeState({ state: "failed", recovery: "restart_runtime" });
        }
      },
    });
    runtime.child = next;
    runtime.rpc = rpc;
    runtime.started = false;
    mcpOAuth = new McpOAuthController({
      rpc,
      vault: vaultDeps(),
      authorize: (begin) =>
        runAuthorization(
          {
            openExternal: async (url) => {
              await shell.openExternal(url);
            },
          },
          begin,
        ),
    });
    materialSync = new McpMaterialSyncCoordinator(() => mcpOAuth!.syncAll());
    runtime.flushBeforeShutdown = () =>
      materialSync!.flush({ withinMs: SHUTDOWN_FLUSH_DEADLINE_MS });
    runtime.rebindHandlers?.();
    return rpc;
  };

  /**
   * Bring a sidecar up: `first`, then fresh processes while an attempt misses
   * its handshake deadline or exits before answering (#57). Resolves once a
   * client is ready; rejects with a SidecarStartError naming the cause.
   */
  const startSidecar = async (
    first: SidecarChildProcess,
    firstSpawnedAt: number,
  ): Promise<void> => {
    // A packaged smoke run keeps one attempt: its acceptance window is fixed.
    const deadlines = smoke ? SIDECAR_INIT_TIMEOUTS_MS.slice(0, 1) : SIDECAR_INIT_TIMEOUTS_MS;
    let next = first;
    let spawnedAt = firstSpawnedAt;
    for (const [index, deadline] of deadlines.entries()) {
      const rpc = attachSidecar(next, deadline);
      let cause: SidecarStartCause;
      try {
        await waitForSidecarWarmup(spawnedAt);
        await rpc.start();
        // Restoration is intentionally background work: an unreachable remote MCP
        // server must not hold the Desktop window behind the adapter's human-sized
        // interactive authorization budget.
        void mcpOAuth?.restoreAll().catch(() => {});
        return;
      } catch (error) {
        cause = sidecarStartCause(error, rpc);
      }
      const retryable = cause === "timeout" || cause === "exited";
      if (runtime.shuttingDown || !retryable || index === deadlines.length - 1) {
        throw new SidecarStartError(cause);
      }
      await discardSidecar(next);
      if (runtime.shuttingDown) throw new SidecarStartError(cause);
      try {
        spawnedAt = Date.now();
        next = spawnSidecar(smoke);
      } catch {
        throw new SidecarStartError("spawn");
      }
    }
  };

  // Restart a sidecar that stopped after it was ready (#58). One restart at a
  // time; a runtime that is still starting or ready is left alone.
  let restarting: Promise<{ ok: boolean }> | null = null;
  const restartRuntime = (): Promise<{ ok: boolean }> => {
    if (restarting) return restarting;
    const state = runtime.rpc.connectionState;
    if (runtime.shuttingDown || (state !== "failed" && state !== "closed")) {
      return Promise.resolve({ ok: !runtime.shuttingDown && state === "ready" });
    }
    runtime.failure = null;
    restarting = (async () => {
      try {
        await discardSidecar(runtime.child);
        if (runtime.shuttingDown) return { ok: false };
        const spawnedAtNow = Date.now();
        let next: SidecarChildProcess;
        try {
          next = spawnSidecar(smoke);
        } catch {
          throw new SidecarStartError("spawn");
        }
        await startSidecar(next, spawnedAtNow);
        if (runtime.shuttingDown) return { ok: false };
        runtime.started = true;
        sendRuntimeState({ state: "ready" });
        return { ok: true };
      } catch (error) {
        if (!runtime.shuttingDown) {
          sendRuntimeState(startFailure(startFailureReason(error)));
        }
        return { ok: false };
      } finally {
        restarting = null;
      }
    })();
    return restarting;
  };

  active = runtime;

  const openRendererWindow = (): BrowserWindow => {
    if (runtime.window && !runtime.window.isDestroyed()) return runtime.window;

    const window = new BrowserWindow({
      width: 1000,
      height: 700,
      show: false,
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        preload: fileURLToPath(new URL("./preload.cjs", import.meta.url)),
        sandbox: true,
      },
    });
    runtime.window = window;

    const chooseDirectory = async (): Promise<string | null> => {
      const result = await dialog.showOpenDialog(window, {
        properties: ["openDirectory"],
      });
      if (result.canceled || result.filePaths.length === 0) return null;
      return result.filePaths[0] ?? null;
    };

    const chooseBackupDestination = async (): Promise<string | null> => {
      const result = await dialog.showSaveDialog(window, {
        defaultPath: "loopplane-backup.zip",
        filters: [{ name: "LoopPlane backup", extensions: ["zip"] }],
      });
      if (result.canceled || !result.filePath) return null;
      return result.filePath;
    };

    const chooseRestoreSource = async (): Promise<string | null> => {
      const result = await dialog.showOpenDialog(window, {
        properties: ["openFile"],
        filters: [{ name: "LoopPlane backup", extensions: ["zip"] }],
      });
      if (result.canceled || result.filePaths.length === 0) return null;
      return result.filePaths[0] ?? null;
    };

    installNavigationGuards(
      {
        webContents: {
          onWillNavigate(listener) {
            window.webContents.on("will-navigate", listener);
          },
          setWindowOpenHandler(handler) {
            window.webContents.setWindowOpenHandler(handler);
          },
          getURL() {
            return window.webContents.getURL();
          },
        },
      },
      { entryUrl },
    );
    installDenyByDefaultPermissions(session.defaultSession);

    const bindHandlers = (): (() => void) => {
      // Bound to the sidecar that is current now; attaching another binds again.
      const rpc = runtime.rpc;
      return registerDesktopIpcHandlers({
        ipcMain,
        rpc,
        expectedSenderId: window.webContents.id,
        expectedSenderUrl: entryUrl,
        status: async () => ({
          ready: rpc.connectionState === "ready",
          startedWithProvider,
          ...(runtime.failure === null ? {} : { failure: runtime.failure }),
        }),
        restartRuntime,
        onShutdown: async () => {
          await teardownRuntime(runtime);
          app.quit();
        },
        chooseDirectory,
        chooseBackupDestination,
        chooseRestoreSource,
        providerVault: {
          get: () =>
            publicProviderView(readProviderConfig(vaultDeps()), process.env),
          save: (input) => writeProviderConfig(vaultDeps(), input),
          clear: () => {
            clearProviderConfig(vaultDeps());
          },
          relaunch: () => {
            app.relaunch();
            app.quit();
          },
        },
        mcpOAuth: mcpOAuth ?? undefined,
      });
    };

    runtime.disposeHandlers = bindHandlers();
    runtime.rebindHandlers = () => {
      // During a renderer reload there is no registration; the finished load
      // binds against whichever sidecar is current by then.
      if (runtime.disposeHandlers === null) return;
      runtime.disposeHandlers();
      runtime.disposeHandlers = bindHandlers();
    };

    // Renderer reload: keep initial handlers available through the first load,
    // then drop registrations for an old frame and re-bind after later loads.
    let rendererLoaded = false;
    window.webContents.on("did-start-navigation", (details) => {
      if (!rendererLoaded) return;
      if (!details.isMainFrame || details.isSameDocument) return;
      // The old page is gone: its bindings, the file-change grant, which the new page would
      // not show (ADR 0031 D7), and its conversations, whose runs nobody could answer any
      // more (#180). The reload does not wait.
      runtime.disposeHandlers?.();
      runtime.disposeHandlers = null;
      void runtime.rpc.revokeFileChangeGrants();
      runtime.rpc.releaseForReload();
    });
    window.webContents.on("did-finish-load", () => {
      if (runtime.shuttingDown || window.isDestroyed()) return;
      const reloaded = rendererLoaded;
      if (rendererLoaded) {
        runtime.disposeHandlers = bindHandlers();
      } else {
        rendererLoaded = true;
      }
      sendCurrentState({ reloaded });
    });

    window.on("closed", () => {
      if (runtime.window === window) runtime.window = null;
      void (async () => {
        await teardownRuntime(runtime);
        if (active === runtime) active = null;
        app.quit();
      })();
    });

    return window;
  };

  // Overlap the sidecar handshake with Electron/renderer startup: one packaged
  // smoke deadline covers window + accessible locators + a usable runtime, and a
  // handshake serialized after the renderer load spends that budget twice.
  const sidecarStart = (async () => {
    await startSidecar(child, spawnedAt);
  })();
  // Keep the rejection handled until the join below re-raises it in context.
  sidecarStart.catch(() => {});

  void (async () => {
    try {
      await rendererReady;
      const window = openRendererWindow();
      const rendererLoad = window.loadFile(entryPath);
      await rendererLoad;
      window.show();
      await sidecarStart;
      if (runtime.shuttingDown) return;
      runtime.started = true;
      sendCurrentState({ reloaded: false });
    } catch (error) {
      if (runtime.shuttingDown) return;
      const reason = startFailureReason(error);
      if (smoke) {
        const window = openRendererWindow();
        const sendFailed = (): void => sendRuntimeState(startFailure(reason));
        // Reloading a renderer that already mounted drops its status
        // subscription, so this one-shot diagnostic would be delivered to a
        // frame that no longer exists. Only load a window that never started.
        if (window.webContents.getURL()) {
          sendFailed();
        } else {
          window.webContents.once("did-finish-load", sendFailed);
          await window.loadFile(entryPath);
        }
        window.show();
        return;
      }
      showErrorBox(RUNTIME_FAILURE_TEXT[reason]);
      await teardownRuntime(runtime, { force: true });
      app.quit();
    }
  })();
}

let smoke: PackagedSmokeOptions | null = null;
let smokeInvalid = false;
try {
  smoke = packagedSmokeOptions();
} catch {
  smokeInvalid = true;
}

const rendererReady = app.whenReady().then(() => {
  if (smokeInvalid) {
    showErrorBox(ERROR_BOX_TEXT.smokeInvalid);
    app.quit();
    return;
  }
  if (smoke) {
    app.setAccessibilitySupportEnabled(true);
  } else if (app.isPackaged) {
    Menu.setApplicationMenu(Menu.buildFromTemplate(packagedMenuTemplate(process.platform)));
  }
});

if (!smokeInvalid) {
  if (smoke) {
    createWindow(smoke, rendererReady);
  } else {
    void rendererReady.then(() => createWindow(null));
  }
}

app.on("window-all-closed", () => {
  if (!active) app.quit();
});

// Last-chance: no orphan sidecar after app quit.
app.on("before-quit", (event) => {
  if (!active) return;
  event.preventDefault();
  const runtime = active;
  void (async () => {
    await teardownRuntime(runtime);
    if (active === runtime) active = null;
    app.quit();
  })();
});
