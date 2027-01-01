// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, within } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { SessionSummary } from "../api/types";
import { App } from "../App";

const sourcePath = decodeURIComponent(import.meta.url.replace(/^file:\/\//, "")).replace(
  /^\/([A-Za-z]:)/,
  "$1",
);
const sourceDir = sourcePath.slice(0, Math.max(sourcePath.lastIndexOf("/"), sourcePath.lastIndexOf("\\")));
const webStyles = readFileSync(`${sourceDir}/../styles.css`, "utf8");
const presentationStyles = readFileSync(
  `${sourceDir}/../../../../packages/cowork-presentation/src/styles.css`,
  "utf8",
);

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
    messages: async () => ({ open: true, running: false, stored: true, items: [] }),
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
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("centers the greeting with one composer card and keeps the sidebar to search and chats", async () => {
    expect(presentationStyles).toContain('.conversation-row[data-keep-actions="true"] .conversation-actions');
    expect(webStyles).toContain(".composer-surface .model-selector");

    render(<App client={makeClient()} />);
    expect(await screen.findByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "empty");
    expect(document.querySelector(".sidebar-title")).toBeNull();

    const search = screen.getByLabelText("Search conversations");
    const newChat = within(screen.getByRole("navigation", { name: "Conversations" })).getByRole("button", {
      name: "New conversation",
    });
    expect(newChat.compareDocumentPosition(search) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    insideCard(screen.getByLabelText("prompt"));
    insideCard(await screen.findByLabelText("model"));
    insideCard(screen.getByLabelText("attach files"));
  });

  it("keeps the card at the bottom once a message exists", async () => {
    render(
      <App
        client={makeClient({
          listSessions: async () => [session()],
          messages: async () => ({
            open: true,
            running: false,
            stored: true,
            items: [
              { position: 2, recorded_at: "2026-12-18T01:00:00Z", role: "assistant", blocks: [{ kind: "text", text: "already said" }] },
              { position: 3, recorded_at: "2026-12-18T01:00:01Z", ended: "natural-completion", turns_taken: 1 },
            ],
          }),
        })}
      />,
    );

    fireEvent.click(await screen.findByText("Alpha"));
    expect(await screen.findByText("already said")).toBeInTheDocument();
    expect(document.querySelector(".shell")).toHaveAttribute("data-chat-stage", "thread");
    const model = screen.getByText("Active model: Claude Opus");
    insideCard(model);
    expect(document.querySelector(".chat-header")?.contains(model)).toBe(false);
    insideCard(await screen.findByLabelText("Next chat model"));
    insideCard(screen.getByLabelText("attach files"));
    expect(screen.getByRole("button", { name: "Unstar conversation Alpha" })).toHaveAttribute(
      "data-starred",
      "true",
    );
    expect(screen.getByRole("article", { name: "LoopPlane message" }).querySelector(".message-role")).toBeNull();
  });
});
