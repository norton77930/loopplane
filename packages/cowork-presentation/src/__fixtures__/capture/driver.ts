// Browser side of the capture route (issue #72): reads the state from the page URL,
// sets the theme and language the way a person's earlier choice would, lets the
// surface mount its real app over a scripted host, then drives the app to the state
// and raises `data-capture-ready` on <html> for the capture script to shoot.
//
// URL: capture.html?view=<view>&theme=light|dark&lang=en|zh-TW

import { persistTheme, type Theme } from "../../theme";
import { REDESIGN_FIXTURES, type FixtureLocale, type RedesignFixture } from "../redesign";
import { installClock } from "./clock";
import {
  captureState,
  type CaptureDriver,
  type CaptureState,
  type CaptureSurface,
  type ControlName,
} from "./states";

export interface CaptureRequest {
  state: CaptureState;
  theme: Theme;
  lang: FixtureLocale;
  fix: RedesignFixture;
}

const LOCALE_KEY = "loopplane-locale";

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

async function waitFor<T>(find: () => T | null | undefined, what: string, ms = 4000): Promise<T> {
  const until = Date.now() + ms;
  for (;;) {
    const found = find();
    if (found) return found;
    if (Date.now() > until) throw new Error(`capture: ${what} not found`);
    await wait(50);
  }
}

/** Read the request from the URL and store the theme and language before the app starts. */
export function readCaptureRequest(surface: CaptureSurface): CaptureRequest {
  const params = new URLSearchParams(location.search);
  const view = params.get("view") ?? "tool";
  const state = captureState(view);
  if (!state || !state.surfaces.includes(surface)) throw new Error(`capture: no ${surface} state "${view}"`);
  const theme: Theme = params.get("theme") === "dark" ? "dark" : "light";
  const lang: FixtureLocale = params.get("lang") === "zh-TW" ? "zh-TW" : "en";
  persistTheme(theme);
  localStorage.setItem(LOCALE_KEY, lang);
  return { state, theme, lang, fix: REDESIGN_FIXTURES[lang] };
}

function accessibleName(element: Element): string {
  return (element.getAttribute("aria-label") ?? element.textContent ?? "").trim();
}

function setFieldValue(field: HTMLTextAreaElement | HTMLInputElement, value: string): void {
  // React tracks the value itself; going through the prototype setter lets its onChange see the edit.
  const prototype = field instanceof HTMLInputElement ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
  setter?.call(field, value);
  field.dispatchEvent(new Event("input", { bubbles: true }));
}

/** Type the prompt into the composer and press its send button, as a person would. */
async function send(prompt: string): Promise<void> {
  const textarea = await waitFor(
    () => [...document.querySelectorAll("form textarea")].find((t) => !(t as HTMLTextAreaElement).disabled) as HTMLTextAreaElement | undefined,
    "composer",
  );
  setFieldValue(textarea, prompt);
  const submit = await waitFor(() => {
    const button = textarea.form?.querySelector<HTMLButtonElement>('button[type="submit"]');
    return button && !button.disabled ? button : null;
  }, "send button");
  submit.click();
}

/** Drive the mounted app to the requested state, then mark the page ready to shoot. */
export async function driveCapture(surface: CaptureSurface, request: CaptureRequest): Promise<void> {
  const { state, lang, fix } = request;
  const driver: CaptureDriver = {
    surface,
    lang,
    fix,
    settle: (ms = 300) => wait(ms),
    async click(name: ControlName) {
      const label = name[surface]?.[lang];
      if (!label) return;
      const button = await waitFor(
        () => [...document.querySelectorAll("button")].find((b) => accessibleName(b) === label),
        `button "${label}"`,
      );
      button.click();
      await wait(300);
    },
    async press(selector: string) {
      (await waitFor(() => document.querySelector<HTMLElement>(selector), selector)).click();
      await wait(300);
    },
    async fill(selector: string, value: string) {
      const field = await waitFor(() => document.querySelector<HTMLInputElement>(selector), selector);
      setFieldValue(field, value);
      await wait(200);
    },
    async scrollToTop(selector: string) {
      const element = await waitFor(() => document.querySelector<HTMLElement>(selector), selector);
      element.scrollTop = 0;
      element.dispatchEvent(new Event("scroll"));
      await wait(300);
    },
    async send(prompt: string) {
      installClock();
      await send(prompt);
      await wait(800);
    },
    async openConversation(title: string) {
      const panel = await waitFor(() => document.querySelector<HTMLElement>(".conversation-panel"), "conversation panel");
      if (panel.hidden) {
        document.querySelector<HTMLButtonElement>(`button[aria-controls="${panel.id}"]`)?.click();
        await wait(300);
      }
      const row = await waitFor(
        () => [...panel.querySelectorAll("button")].find((button) => button.textContent?.includes(title)),
        `conversation "${title}"`,
      );
      row.click();
      await wait(500);
    },
    async clickIfExpanded(name: ControlName) {
      const label = name[surface]?.[lang];
      if (!label) return;
      const button = await waitFor(
        () => [...document.querySelectorAll("button")].find((b) => accessibleName(b) === label),
        `button "${label}"`,
      );
      if (button.getAttribute("aria-expanded") !== "true") return;
      button.click();
      await wait(300);
    },
  };
  try {
    await wait(400);
    const run = state.run?.(fix);
    if (run) {
      for (const turn of run.earlier ?? []) await driver.send(turn.prompt);
      await driver.send(run.prompt);
    }
    await state.then?.(driver);
    await wait(500);
  } catch (error) {
    document.documentElement.setAttribute("data-capture-error", String(error));
  }
  document.documentElement.setAttribute("data-capture-ready", "");
}
