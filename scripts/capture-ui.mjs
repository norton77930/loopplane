#!/usr/bin/env node
// Capture the real web and desktop UI from fixture data in headless Chrome (issue #72).
//
//   npm run capture                                   every state, both themes, both languages
//   npm run capture -- --view tool,approval --theme dark --lang zh-TW --surface desktop --width 1280,1024
//
// Each surface's capture entry (apps/<surface>/capture.html) is built with that app's own
// Vite config into .capture/build/<surface>, served locally, and driven to each state
// listed in packages/cowork-presentation/src/__fixtures__/capture/states.ts.
// PNGs land in .capture/shots/<view>__<theme>__<lang>__<surface>.png; a width other than
// 1280 adds "@<width>" to the name. Both folders are git-ignored.
// Options: --view --theme --lang --surface --width (comma lists), --height (800),
// --out <dir>, --chrome <path> (or CHROME_PATH), --no-build (reuse the last build),
// --lists loading|failed (desktop only: the lists are not answered, or fail; adds "+lists-<value>").

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DEFAULT_CHROME = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "/usr/bin/google-chrome",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];

function parseArgs(argv) {
  const args = { height: 800, out: join(REPO, ".capture", "shots"), build: true };
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i].replace(/^--/, "");
    if (key === "no-build") args.build = false;
    else args[key] = argv[++i];
  }
  const list = (value, all) => (value && value !== "all" ? String(value).split(",") : all);
  return {
    views: list(args.view, null),
    themes: list(args.theme, ["light", "dark"]),
    langs: list(args.lang, ["en", "zh-TW"]),
    surfaces: list(args.surface, ["desktop", "web"]),
    widths: list(args.width, ["1280"]).map(Number),
    height: Number(args.height),
    out: resolve(args.out),
    chrome: args.chrome ?? process.env.CHROME_PATH ?? DEFAULT_CHROME.find((path) => existsSync(path)),
    build: args.build,
    lists: args.lists,
  };
}

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

async function loadVite() {
  // Vite's ESM entry; `require.resolve("vite")` would pick its deprecated CJS build.
  const require = createRequire(join(REPO, "apps", "web", "package.json"));
  const pkg = require.resolve("vite/package.json");
  return import(pathToFileURL(join(dirname(pkg), "dist", "node", "index.js")).href);
}

/** The state list, read from the shared registry through Vite so this script never copies it. */
async function loadStates(vite) {
  const server = await vite.createServer({
    configFile: false,
    root: join(REPO, "packages", "cowork-presentation"),
    logLevel: "error",
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
    optimizeDeps: { noDiscovery: true, include: [] },
  });
  try {
    const mod = await server.ssrLoadModule("/src/__fixtures__/capture/states.ts");
    return mod.CAPTURE_STATES.map(({ view, surfaces }) => ({ view, surfaces }));
  } finally {
    await server.close();
  }
}

/** Build one surface's capture entry with its own Vite config, then serve it. */
async function serveSurface(vite, surface, build) {
  const root = join(REPO, "apps", surface);
  const outDir = join(REPO, ".capture", "build", surface);
  const loaded = await vite.loadConfigFromFile(
    { command: "build", mode: "production" },
    join(root, "vite.config.ts"),
    root,
    "error",
  );
  const config = loaded.config;
  // The desktop config also emits the Electron main and preload bundles; a capture needs neither.
  const plugins = (config.plugins ?? []).flat().filter((plugin) => plugin && plugin.name !== "loopplane-electron-bundles");
  // Loading the state list starts a Vite dev server, which sets NODE_ENV=development; a
  // development build runs StrictMode's double effects, which the desktop App does not survive.
  process.env.NODE_ENV = "production";
  const inline = {
    ...config,
    mode: "production",
    configFile: false,
    root,
    base: "./",
    plugins,
    logLevel: "warn",
    build: {
      ...config.build,
      outDir,
      emptyOutDir: true,
      rollupOptions: { ...config.build?.rollupOptions, input: join(root, "capture.html") },
    },
    preview: { host: "127.0.0.1", port: surface === "web" ? 4317 : 4318, strictPort: false },
  };
  delete inline.test;
  if (build || !existsSync(join(outDir, "capture.html"))) await vite.build(inline);
  const server = await vite.preview(inline);
  const base = server.resolvedUrls.local[0];
  return { url: new URL("capture.html", base).href, close: () => server.close() };
}

/** A minimal DevTools-protocol client over one browser websocket. */
async function launchChrome(chromePath) {
  const profile = mkdtempSync(join(tmpdir(), "loopplane-capture-"));
  const chrome = spawn(
    chromePath,
    [
      "--headless=new",
      "--disable-gpu",
      "--hide-scrollbars",
      "--no-first-run",
      "--no-default-browser-check",
      "--force-device-scale-factor=1",
      "--remote-debugging-port=0",
      `--user-data-dir=${profile}`,
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  const portFile = join(profile, "DevToolsActivePort");
  for (let i = 0; i < 200 && !existsSync(portFile); i++) await wait(50);
  const [port, path] = readFileSync(portFile, "utf8").trim().split("\n");
  const socket = new WebSocket(`ws://127.0.0.1:${port}${path}`);
  await new Promise((done, fail) => {
    socket.onopen = done;
    socket.onerror = fail;
  });
  let next = 0;
  const pending = new Map();
  const listeners = new Set();
  socket.onmessage = (message) => {
    const data = JSON.parse(message.data);
    if (data.method) listeners.forEach((listener) => listener(data));
    const call = pending.get(data.id);
    if (!call) return;
    pending.delete(data.id);
    if (data.error) call.fail(new Error(data.error.message));
    else call.done(data.result);
  };
  const send = (method, params = {}, sessionId) =>
    new Promise((done, fail) => {
      const id = ++next;
      pending.set(id, { done, fail });
      socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    });
  const close = async () => {
    try {
      await send("Browser.close");
    } catch {
      /* already gone */
    }
    socket.close();
    await new Promise((done) => (chrome.exitCode !== null ? done() : chrome.once("exit", done)));
    rmSync(profile, { recursive: true, force: true });
  };
  return { send, close, listeners };
}

async function openPage(browser) {
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params) => browser.send(method, params, sessionId);
  await send("Page.enable");
  await send("Runtime.enable");
  // Page errors, kept so a failed shot can say what went wrong in the app.
  send.errors = [];
  browser.listeners.add((event) => {
    if (event.sessionId !== sessionId) return;
    if (event.method === "Runtime.exceptionThrown") {
      send.errors.push(event.params.exceptionDetails.exception?.description ?? event.params.exceptionDetails.text);
    } else if (event.method === "Runtime.consoleAPICalled" && event.params.type === "error") {
      send.errors.push(event.params.args.map((arg) => arg.value ?? arg.description ?? "").join(" "));
    }
  });
  return send;
}

async function shoot(page, url, { width, height }, file) {
  await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await page("Storage.clearDataForOrigin", { origin: new URL(url).origin, storageTypes: "local_storage,session_storage" });
  page.errors.length = 0;
  await page("Page.navigate", { url });
  let outcome = null;
  for (let i = 0; i < 300 && outcome === null; i++) {
    await wait(100);
    const { result } = await page("Runtime.evaluate", {
      expression:
        "document.documentElement.hasAttribute('data-capture-ready') ? (document.documentElement.getAttribute('data-capture-error') || 'ok') : null",
      returnByValue: true,
    });
    outcome = result.value ?? null;
  }
  if (outcome === null) outcome = "timed out waiting for data-capture-ready";
  if (outcome !== "ok" && page.errors.length) outcome += `\n  page errors:\n  ${page.errors.slice(0, 5).join("\n  ")}`;
  const { data } = await page("Page.captureScreenshot", { format: "png" });
  writeFileSync(file, Buffer.from(data, "base64"));
  return outcome;
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  if (!options.chrome) throw new Error("Chrome not found: pass --chrome <path> or set CHROME_PATH");
  mkdirSync(options.out, { recursive: true });
  const vite = await loadVite();
  const states = (await loadStates(vite)).filter((state) => !options.views || options.views.includes(state.view));
  if (states.length === 0) throw new Error(`no capture state named ${options.views}`);
  const browser = await launchChrome(options.chrome);
  let failed = 0;
  try {
    const page = await openPage(browser);
    for (const surface of options.surfaces) {
      const wanted = states.filter((state) => state.surfaces.includes(surface));
      if (wanted.length === 0) continue;
      const server = await serveSurface(vite, surface, options.build);
      try {
        for (const state of wanted) {
          for (const width of options.widths) {
            for (const theme of options.themes) {
              for (const lang of options.langs) {
                const unread = surface === "desktop" ? options.lists : undefined;
                const name = `${state.view}__${theme}__${lang}__${surface}${width === 1280 ? "" : `@${width}`}${unread ? `+lists-${unread}` : ""}.png`;
                const file = join(options.out, name);
                const query = new URLSearchParams({ view: state.view, theme, lang, ...(unread ? { lists: unread } : {}) });
                const outcome = await shoot(page, `${server.url}?${query}`, { width, height: options.height }, file);
                if (outcome === "ok") console.log(`ok ${file}`);
                else {
                  failed++;
                  console.log(`FAILED ${file}: ${outcome}`);
                }
              }
            }
          }
        }
      } finally {
        await server.close();
      }
    }
  } finally {
    await browser.close();
  }
  if (failed) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
