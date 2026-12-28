/**
 * While an approval or a question waits in a narrow window, the conversation shows what the
 * person asked (#153). jsdom lays nothing out, so the view's sizes are scripted here.
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MessageList } from "../components/MessageList";
import type { ConversationEntry } from "../state/chat";

/** Where the last message the person sent starts in the transcript, and how much the view shows. */
const ASKED_AT = 400;
const ROOM = 300;

const entries = (reply = "looking"): ConversationEntry[] => [
  { kind: "user", text: "first" },
  { kind: "assistant", text: "done" },
  { kind: "user", text: "asked" },
  { kind: "assistant", text: reply },
];

let narrow = true;
let observers: Array<() => void> = [];

beforeEach(() => {
  narrow = true;
  observers = [];
  window.matchMedia = ((query: string) => ({
    matches: query === "(max-width: 899px)" && narrow,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as unknown as typeof window.matchMedia;
  globalThis.ResizeObserver = class {
    constructor(callback: () => void) {
      observers.push(callback);
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(() => {
  vi.restoreAllMocks();
  delete (window as { matchMedia?: unknown }).matchMedia;
  delete (globalThis as { ResizeObserver?: unknown }).ResizeObserver;
});

/** A 300 px view over a 1000 px transcript (1300 once the reply grew), clamped as a browser does. */
function scrollingView() {
  const view = render(<MessageList entries={entries()} />);
  const region = screen.getByTestId("messages");
  let top = 0;
  let room = ROOM;
  const total = () => (region.textContent?.includes("more") ? 1300 : 1000);
  const clamp = () => (top = Math.max(0, Math.min(top, total() - room)));
  Object.defineProperty(region, "scrollHeight", { get: total, configurable: true });
  Object.defineProperty(region, "clientHeight", { get: () => room, configurable: true });
  Object.defineProperty(region, "scrollTop", {
    get: () => (room ? clamp() : 0),
    set: (value: number) => {
      if (!room) return;
      top = value;
      clamp();
    },
    configurable: true,
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const y = this.classList.contains("message-user") ? (this.textContent?.startsWith("asked") ? ASKED_AT : 0) - region.scrollTop : 0;
    return { top: y, bottom: y, left: 0, right: 0, width: 0, height: 0, x: 0, y, toJSON: () => null };
  });
  region.scrollTop = 700;
  fireEvent.scroll(region);
  const resize = (next = room) => {
    room = next;
    act(() => observers.forEach((observer) => observer()));
  };
  return {
    region,
    resize,
    draw(waitingFor?: string, reply?: string) {
      view.rerender(<MessageList entries={entries(reply)} waitingFor={waitingFor} />);
      // The browser reports the move this caused.
      fireEvent.scroll(region);
    },
    scrollTo(value: number) {
      region.scrollTop = value;
      fireEvent.scroll(region);
    },
    jump: () => screen.queryByRole("button", { name: "Jump to latest" }),
  };
}

const AT_ASKED = ASKED_AT - 8;

describe("a waiting approval or question in a narrow window", () => {
  it("shows the top of the person's last message, 8 px above it", () => {
    const { region, draw, jump } = scrollingView();

    draw("request-1");

    expect(region.scrollTop).toBe(AT_ASKED);
    expect(jump()).not.toBeNull();
  });

  it("stays there while text arrives and while the room changes", () => {
    const { region, draw, resize } = scrollingView();
    draw("request-1");

    draw("request-1", "looking, and more");
    resize(260);

    expect(region.scrollTop).toBe(AT_ASKED);
  });

  it("does not pull back a reader who scrolled afterwards", () => {
    const { region, draw, resize, scrollTo } = scrollingView();
    draw("request-1");

    scrollTo(100);
    draw("request-1", "looking, and more");
    resize(260);

    expect(region.scrollTop).toBe(100);
  });

  it("does not pull back a reader whose scroll event is still on the way", () => {
    const { region, draw, resize } = scrollingView();
    draw("request-1");

    region.scrollTop = 100;
    resize(260);

    expect(region.scrollTop).toBe(100);
  });

  it("follows the reply again once it is answered", () => {
    const { region, draw, jump } = scrollingView();
    draw("request-1");

    draw(undefined);
    expect(region.scrollTop).toBe(700);
    draw(undefined, "looking, and more");

    expect(region.scrollTop).toBe(1000);
    expect(jump()).toBeNull();
  });

  it("leaves a reader who scrolled while it waited where they are once it is answered", () => {
    const { region, draw, scrollTo } = scrollingView();
    draw("request-1");

    scrollTo(100);
    draw(undefined, "looking, and more");

    expect(region.scrollTop).toBe(100);
  });

  it("does not start following for a reader who had scrolled up before it", () => {
    const { region, draw, scrollTo } = scrollingView();
    scrollTo(100);

    draw("request-1");
    expect(region.scrollTop).toBe(AT_ASKED);
    draw(undefined, "looking, and more");

    expect(region.scrollTop).toBe(AT_ASKED);
  });

  it("goes to the last message again for the next request, and follows after it", () => {
    const { region, draw, scrollTo } = scrollingView();
    draw("request-1");
    scrollTo(100);

    draw("request-2");
    expect(region.scrollTop).toBe(AT_ASKED);
    draw(undefined);

    // The reader left during the first request, so they were not following when the second came.
    expect(region.scrollTop).toBe(AT_ASKED);
  });

  it("keeps following across two requests in a row", () => {
    const { region, draw } = scrollingView();
    draw("request-1");

    draw("request-2");
    draw(undefined, "looking, and more");

    expect(region.scrollTop).toBe(1000);
  });

  it("moves there once a list that was not drawn is shown", () => {
    const { region, draw, resize } = scrollingView();
    resize(0);
    draw("request-1");

    resize(ROOM);

    expect(region.scrollTop).toBe(AT_ASKED);
  });

  it("leaves a wide window following the newest line", () => {
    narrow = false;
    const { region, draw, jump } = scrollingView();

    draw("request-1");
    expect(region.scrollTop).toBe(700);
    draw("request-1", "looking, and more");

    expect(region.scrollTop).toBe(1000);
    expect(jump()).toBeNull();
  });
});
