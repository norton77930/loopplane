#!/usr/bin/env node
// Drive the docked approval by keyboard alone in headless Chrome (issue #76, gate
// live-docked-approval-keyboard). It opens the real web and desktop apps on the capture
// route (scripts/capture-ui.mjs builds them), lets the fixture run reach its approval,
// and checks with real key events that
//   1. focus is inside the docked block when it appears,
//   2. the polite live region carries the announcement,
//   3. Tab reaches every action of the block, in order,
//   4. Enter on "Deny" answers it, the block goes, and focus goes back to the element it was on
//      before the approval arrived (the script puts it on the first button of the rail, where a
//      person who had been using the window might have left it, and logs it; when the window had
//      none, it goes to the first entry of the activity column, never <body>),
//   5. the last tool entry can be scrolled fully clear of the column's bottom edge.
// The operation log is printed and written to <out>/docked-approval-keyboard.log.
//
//   node scripts/capture-docked-keyboard.mjs [--out .capture/shots] [--theme light,dark]
//        [--lang en,zh-TW] [--surface desktop,web] [--chrome <path>]
// Exit code 1 when any check fails. Needs the builds from `npm run capture` (it makes
// them when missing). Headless only; it never opens a window.

import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DEFAULT_CHROME = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "/usr/bin/google-chrome",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json" };
const ACTIONS = {
  en: { allow: "Allow", session: "Allow for this conversation", deny: "Deny", stop: "Stop run" },
  "zh-TW": { allow: "允許一次", session: "這個對話都允許", deny: "拒絕", stop: "停止執行" },
};

const argv = process.argv.slice(2);
const arg = (name, fallback) => {
  const at = argv.indexOf(`--${name}`);
  return at >= 0 ? argv[at + 1] : fallback;
};
const options = {
  out: resolve(arg("out", join(REPO, ".capture", "shots"))),
  themes: arg("theme", "light,dark").split(","),
  langs: arg("lang", "en,zh-TW").split(","),
  surfaces: arg("surface", "web,desktop").split(","),
  chrome: arg("chrome", process.env.CHROME_PATH ?? DEFAULT_CHROME.find((path) => existsSync(path))),
};
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const lines = [];
const log = (line) => {
  lines.push(line);
  console.log(line);
};
let failures = 0;
const check = (ok, what) => {
  if (!ok) failures++;
  log(`  ${ok ? "PASS" : "FAIL"} ${what}`);
};

function serve(dir) {
  const server = createServer((request, response) => {
    const file = join(dir, decodeURIComponent(new URL(request.url, "http://x").pathname));
    if (!file.startsWith(dir) || !existsSync(file)) {
      response.writeHead(404).end();
      return;
    }
    response.writeHead(200, { "content-type": TYPES[extname(file)] ?? "application/octet-stream" }).end(readFileSync(file));
  });
  return new Promise((done) => server.listen(0, "127.0.0.1", () => done(server)));
}

async function launchChrome() {
  const profile = mkdtempSync(join(tmpdir(), "loopplane-kbd-"));
  const chrome = spawn(
    options.chrome,
    ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--force-device-scale-factor=1", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"],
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
  const page = (method, params) => browser.send(method, params, sessionId);
  await page("Page.enable");
  await page("Runtime.enable");
  await page("Emulation.setFocusEmulationEnabled", { enabled: true });
  await page("Page.addScriptToEvaluateOnNewDocument", { source: TRACK_FOCUS });
  await page("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
  return page;
}

const evaluate = async (page, expression) => {
  const { result, exceptionDetails } = await page("Runtime.evaluate", { expression, returnByValue: true });
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? exceptionDetails.text);
  return result.value;
};

async function key(page, name, shift = false) {
  const codes = { Tab: [9, "Tab", ""], Enter: [13, "Enter", "\r"] };
  const [code, text, char] = codes[name];
  const modifiers = shift ? 8 : 0;
  await page("Input.dispatchKeyEvent", { type: "keyDown", key: name, code: text, windowsVirtualKeyCode: code, text: char, modifiers });
  await page("Input.dispatchKeyEvent", { type: "keyUp", key: name, code: text, windowsVirtualKeyCode: code, modifiers });
  await wait(120);
}

/**
 * Runs in the page before its own scripts. It puts focus on the first rail button as soon as the
 * rail exists (the capture then sends its prompt), remembers the last element focused outside an
 * approval, and records it at the moment the approval block first appears: the place focus has
 * to come back to when the approval is answered.
 */
const TRACK_FOCUS = `(() => {
  const state = (window.__kbdFocus = { place: null, arrivalEl: null, atArrival: null, seated: false, lastOutside: null });
  const name = (el) => (el.getAttribute("aria-label") || el.textContent || "").trim().replace(/\\s+/g, " ").slice(0, 60) || el.tagName.toLowerCase();
  const describe = (el) => (!el || el === document.body ? "body" : el.tagName.toLowerCase() + " '" + name(el) + "'");
  const inBlock = (el) => !!(el && el.closest && el.closest('[data-testid="approval"], [data-testid="question"]'));
  // A person who had been using the window has focus somewhere: the capture's own steps (sending the
  // prompt, a composer that goes off while the run goes) drop it to <body>, so put it back on the
  // conversation-list button of the rail (never disabled while a run goes; "New conversation" can be)
  // until the approval arrives.
  const seatOnce = () => {
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const button = document.querySelector(".rail-button[aria-expanded]") || document.querySelector(".rail-button:not([disabled])");
    if (button) button.focus();
  };
  const seat = setInterval(() => {
    if (state.atArrival) return clearInterval(seat);
    seatOnce();
  }, 20);
  // The interval alone leaves up to 20 ms in which focus can sit on <body> when the approval
  // arrives, so the run would record no prior focus by chance. Re-seat on every DOM change too
  // (a composer that goes disabled is an attribute change), before the approval is looked for.
  document.addEventListener("focusin", (e) => {
    if (!state.atArrival && !inBlock(e.target)) state.lastOutside = e.target;
  }, true);
  document.addEventListener("focusout", (e) => {
    // Focus that falls to <body> (no element takes it) leaves nothing to return to.
    if (!state.atArrival && !e.relatedTarget && !inBlock(e.target)) state.lastOutside = null;
  }, true);
  new MutationObserver(() => {
    if (state.atArrival) return;
    if (!document.querySelector('[data-testid="approval"]')) {
      seatOnce();
      if (document.activeElement && document.activeElement !== document.body) state.seated = true;
      return;
    }
    state.atArrival = true;
    const active = document.activeElement;
    // The app may already have moved focus into the block in the same render, so the element
    // focused just before is the last one outside the block that took focus, not activeElement.
    state.arrivalEl = active && active !== document.body && !inBlock(active) ? active : state.lastOutside;
    state.place = describe(state.arrivalEl);
  }).observe(document, { childList: true, subtree: true, attributes: true });
  window.__kbdDescribe = describe;
})()`;

/** What has focus, as a person would name it. */
const FOCUSED = `(() => {
  const el = document.activeElement;
  if (!el || el === document.body) return { where: "body", name: "" };
  const block = el.closest('[data-testid="approval"], [data-testid="question"]');
  const name = (el.getAttribute("aria-label") || el.textContent || "").trim().replace(/\\s+/g, " ").slice(0, 60);
  return { where: block ? "block" : "outside", name: name || el.tagName.toLowerCase(), tag: el.tagName.toLowerCase() };
})()`;

async function run(page, surface, theme, lang, url) {
  const names = { ...ACTIONS[lang], ...(surface === "desktop" && lang === "zh-TW" ? { allow: "允許" } : {}) };
  log(`\n== ${surface} / ${theme} / ${lang} ==`);
  // The check needs focus seated outside the block before the approval arrives. When the fixture
  // run reaches the approval in the same render that first draws the window, nothing could be
  // seated: that load proves nothing either way, so load again (at most three times) before judging.
  let ready = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    await evaluate(page, "localStorage.clear()").catch(() => undefined);
    await page("Page.navigate", { url: `${url}?view=approval&theme=${theme}&lang=${lang}` });
    ready = null;
    for (let i = 0; i < 300 && ready === null; i++) {
      await wait(100);
      ready = await evaluate(page, "document.documentElement.hasAttribute('data-capture-ready') ? (document.documentElement.getAttribute('data-capture-error') || 'ok') : null").catch(() => null);
    }
    const seated = await evaluate(page, "window.__kbdFocus?.seated === true").catch(() => false);
    if (seated || attempt === 3) break;
    log(`load ${attempt}: the approval arrived before any focus could be seated; loading again`);
  }
  log(`open: capture route ready = ${ready}`);
  check(ready === "ok", "the fixture run reached the approval");

  const hasBlock = await evaluate(page, `!!document.querySelector('[data-testid="approval"]')`);
  check(hasBlock, "the approval block is on screen");
  const inColumn = await evaluate(
    page,
    `!!document.querySelector('[data-testid="approval"]')?.closest('[aria-label="Activity"], [aria-label="活動"], .activity-column')`,
  );
  check(inColumn, "the block is docked in the activity column (not a dialog)");
  check(!(await evaluate(page, `!!document.querySelector('[role="dialog"], [aria-modal="true"]')`)), "no modal dialog is open");

  const before = await evaluate(page, `window.__kbdFocus?.place ?? null`);
  log(`focus before the approval arrived: ${before}`);
  check(before !== null && before !== "body", "something outside the block had focus before the approval arrived");
  const arrival = await evaluate(page, FOCUSED);
  log(`focus on arrival: ${JSON.stringify(arrival)}`);
  check(arrival.where === "block", "focus moved into the block when it appeared");

  const live = await evaluate(page, `document.querySelector('[data-testid="approval"] [aria-live="polite"]')?.textContent ?? ""`);
  log(`live region (polite): "${live}"`);
  check(live.trim().length > 0, "the polite live region announces the approval");
  const role = await evaluate(page, `document.querySelector('[data-testid="approval"] [aria-live]')?.getAttribute('role')`);
  check(role === "status", "the live region has role=status");

  const wanted = [names.allow, names.session, names.deny, names.stop];
  const expected = surface === "desktop" ? wanted.filter((name) => name !== names.session) : wanted;
  // Backwards from where focus arrived (the desktop opens on Deny, so Allow lies behind it),
  // then forwards through the whole block.
  const seen = [];
  const remember = (at) => {
    if (at.where === "block" && at.tag === "button" && !seen.includes(at.name)) seen.push(at.name);
  };
  for (let i = 0; i < 6; i++) {
    await key(page, "Tab", true);
    const at = await evaluate(page, FOCUSED);
    log(`shift+tab ${i}: ${JSON.stringify(at)}`);
    remember(at);
    if (at.where !== "block") break;
  }
  const order = [];
  for (let i = 0; i < 8; i++) {
    await key(page, "Tab");
    const at = await evaluate(page, FOCUSED);
    log(`tab ${i}: ${JSON.stringify(at)}`);
    if (at.where !== "block") break;
    remember(at);
    if (at.tag === "button") order.push(at.name);
  }
  check(
    expected.every((name) => seen.includes(name)),
    `Tab reaches every action: ${expected.join(" | ")}${surface === "desktop" ? " (a file write offers no whole-conversation scope: ADR 0023 D5)" : ""}`,
  );
  check(JSON.stringify(order) === JSON.stringify(expected), `forward Tab order is the reading order (saw ${order.join(" > ")})`);

  // Back to Deny with Shift+Tab (it comes just before Stop run), then press Enter.
  for (let i = 0; i < 8; i++) {
    const at = await evaluate(page, FOCUSED);
    if (at.name === names.deny) break;
    await key(page, "Tab", true);
  }
  const onDeny = await evaluate(page, FOCUSED);
  check(onDeny.name === names.deny, `focus is on "${names.deny}"`);
  await key(page, "Enter");
  await wait(600);
  log("Enter pressed on the focused Deny button");
  check(!(await evaluate(page, `!!document.querySelector('[data-testid="approval"]')`)), "answering removed the block");
  const after = await evaluate(page, FOCUSED);
  log(`focus after the answer: ${JSON.stringify(after)}`);
  check(after.where !== "body", "focus did not fall to <body> after the answer");
  const back = await evaluate(page, `(() => ({ same: document.activeElement === window.__kbdFocus?.arrivalEl, now: window.__kbdDescribe(document.activeElement) }))()`);
  log(`focus after the answer: ${back.now}; before the approval: ${before}`);
  check(back.same, "answering returned focus to the element that had it before the approval arrived");
}

/** The scroll check on the unanswered approval: the last tool entry can be brought clear of the column's bottom edge. */
async function lastEntry(page, surface, theme, lang, url) {
  log(`\n== ${surface} / ${theme} / ${lang}: last tool entry ==`);
  await page("Page.navigate", { url: `${url}?view=approval&theme=${theme}&lang=${lang}` });
  for (let i = 0; i < 300; i++) {
    await wait(100);
    if (await evaluate(page, "document.documentElement.hasAttribute('data-capture-ready')").catch(() => false)) break;
  }
  const gap = await evaluate(
    page,
    `(() => {
      const body = document.querySelector('.activity-body');
      const entries = body.querySelectorAll('.timeline-entry');
      const last = entries[entries.length - 1];
      body.scrollTop = body.scrollHeight;
      const column = document.querySelector('.activity-column').getBoundingClientRect();
      const bar = document.querySelector('.inspection-foot');
      const floor = bar ? bar.getBoundingClientRect().top : column.bottom;
      return { entries: entries.length, below: Math.round(last.getBoundingClientRect().bottom - floor) };
    })()`,
  );
  log(`scrolled to the end: ${JSON.stringify(gap)} (below <= 0 means fully clear)`);
  check(gap.entries > 0 && gap.below <= 0, "the last tool entry is fully visible once scrolled to the end");
}

async function main() {
  if (!options.chrome) throw new Error("Chrome not found: pass --chrome <path> or set CHROME_PATH");
  mkdirSync(options.out, { recursive: true });
  for (const surface of options.surfaces) {
    if (!existsSync(join(REPO, ".capture", "build", surface, "capture.html"))) {
      log(`building ${surface} capture entry`);
      const built = spawnSync(process.execPath, [join(REPO, "scripts", "capture-ui.mjs"), "--view", "approval", "--theme", "light", "--lang", "en", "--surface", surface, "--out", join(tmpdir(), "loopplane-kbd-warm")], { stdio: "inherit" });
      if (built.status !== 0) throw new Error(`building the ${surface} capture entry failed`);
    }
  }
  log(`docked approval, keyboard only: ${new Date().toISOString()}`);
  const browser = await launchChrome();
  try {
    const page = await openPage(browser);
    for (const surface of options.surfaces) {
      const server = await serve(join(REPO, ".capture", "build", surface));
      const url = `http://127.0.0.1:${server.address().port}/capture.html`;
      try {
        for (const theme of options.themes) {
          for (const lang of options.langs) {
            await run(page, surface, theme, lang, url);
          }
        }
        await lastEntry(page, surface, options.themes[0], options.langs[0], url);
      } finally {
        server.close();
      }
    }
  } finally {
    await browser.close();
  }
  log(`\n${failures === 0 ? "ALL CHECKS PASSED" : `${failures} CHECK(S) FAILED`}`);
  writeFileSync(join(options.out, "docked-approval-keyboard.log"), lines.join("\n") + "\n");
  if (failures) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
