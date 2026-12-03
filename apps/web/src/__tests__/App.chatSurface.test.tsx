// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { SessionSummary } from "../api/types";
import { App } from "../App";

const sourcePath = decodeURIComponent(import.meta.url.replace(/^file:\/\//, "")).replace(
  /^\/([A-Za-z]:)/,
  "$1",
);
const sourceDir = sourcePath.slice(0, Math.max(sourcePath.lastIndexOf("/"), sourcePath.lastIndexOf("\\")));
const webStyles = readFileSync(`${sourceDir}/../styles.css`, "utf8");

const session = (over: Partial<SessionSummary> = {}): SessionSummary => ({
  session_id: "s1",
  label: "Alpha",
  last_active_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  starred: true,
  model: "claude-opus",
  ...over,
});

function makeClient(overrides: Record<string, unknown> = {}): ApiClient {
  return {
    openSession: async () => ({ session_id: "s1" }),
    streamSession: async function* () {
      /* quiet */
    },
    submit: async () => ({}),
    listSessions: async () => [],
    answerApproval: async () => undefined,
    answerQuestion: async () => undefined,
    cancel: async () => undefined,
    history: async () => [],
    listModels: async () => [{ id: "claude-opus", label: "Claude Opus" }],
    uploadFile: async () => ({ reference: "r", name: "f" }),
    starSession: async () => undefined,
    unstarSession: async () => undefined,
    searchSessions: async () => [],
    forkSession: async () => ({ session_id: "fork" }),
    bulkDeleteSessions: async () => ({ deleted: [] }),
    ...overrides,
  } as unknown as ApiClient;
}

function insideCard(node: Element) {
  expect(node.closest(".composer-surface")).not.toBeNull();
}

describe("App chat surface", () => {
  beforeEach(() => {
    localStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("centers the greeting with one composer card and keeps the sidebar to search and chats", async () => {
    expect(webStyles).toContain('.session-star[data-starred="true"]');
    expect(webStyles).toContain(".composer-surface .model-selector");

    render(<App client={makeClient()} />);
    expect(await screen.findByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "empty");
    expect(document.querySelector(".sidebar-title")).toBeNull();

    const search = screen.getByLabelText("search sessions");
    const newChat = screen.getByRole("button", { name: "New chat" });
    expect(search.compareDocumentPosition(newChat) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    insideCard(screen.getByLabelText("prompt"));
    insideCard(await screen.findByLabelText("model"));
    insideCard(screen.getByLabelText("attach files"));
  });

  it("keeps the card at the bottom once a message exists", async () => {
    render(
      <App
        client={makeClient({
          listSessions: async () => [session()],
          history: async () => [
            { type: "assistant-output-increment", payload: { text: "already said" } },
          ],
        })}
      />,
    );

    fireEvent.click(await screen.findByText("Alpha"));
    expect(await screen.findByText("already said")).toBeInTheDocument();
    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "thread");
    const model = screen.getByText("Active model: claude-opus");
    insideCard(model);
    expect(document.querySelector(".chat-header")?.contains(model)).toBe(false);
    insideCard(await screen.findByLabelText("Next chat model"));
    insideCard(screen.getByLabelText("attach files"));
    expect(screen.getByRole("button", { name: "unstar session Alpha" })).toHaveAttribute(
      "data-starred",
      "true",
    );
    expect(screen.getByRole("article", { name: "LoopPlane message" }).querySelector(".message-role")).toBeNull();
  });
});
