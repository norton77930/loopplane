// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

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
  starred: false,
  model: "claude-opus",
  ...over,
});

function makeClient(overrides: Record<string, unknown> = {}): ApiClient {
  return {
    openSession: async () => ({ session_id: "s1" }),
    streamSession: async function* () {
      /* quiet by default */
    },
    submit: async () => ({}),
    listSessions: async () => [],
    answerApproval: async () => undefined,
    answerQuestion: async () => undefined,
    cancel: async () => undefined,
    messages: async () => ({ open: true, running: false, stored: true, items: [] }),
    listModels: async () => [],
    uploadFile: async () => ({ reference: "r", name: "f" }),
    starSession: async () => undefined,
    unstarSession: async () => undefined,
    searchSessions: async () => [],
    forkSession: async () => ({ session_id: "fork" }),
    bulkDeleteSessions: async () => ({ deleted: [] }),
    ...overrides,
  } as unknown as ApiClient;
}

function shell(): HTMLElement {
  const node = document.querySelector(".shell");
  if (!(node instanceof HTMLElement)) throw new Error("shipped shell was not rendered");
  return node;
}

describe("App chat stage", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("centers an empty conversation and returns the composer to the bottom once a message exists", async () => {
    const view = render(<App client={makeClient()} />);

    expect(await screen.findByTestId("messages")).toBeInTheDocument();
    expect(shell()).toHaveAttribute("data-chat-stage", "empty");
    expect(screen.getByLabelText("prompt").closest(".composer-slot")).not.toBeNull();
    expect(screen.getByRole("heading", { name: "Start a conversation" }).closest(".chat-content")).not.toBeNull();

    const search = screen.getByLabelText("Search conversations");
    const newChat = within(screen.getByRole("navigation", { name: "Conversations" })).getByRole("button", {
      name: "New conversation",
    });
    expect(newChat.compareDocumentPosition(search) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByText("hello")).toBeInTheDocument();
    expect(shell()).toHaveAttribute("data-chat-stage", "thread");
    expect(screen.getByLabelText("prompt").closest(".composer-slot")).not.toBeNull();
    const transcript = shell().querySelector(".chat-content");
    const composerSlot = shell().querySelector(".composer-slot");
    if (!transcript || !composerSlot) throw new Error("conversation column is missing a slot");
    expect(transcript.compareDocumentPosition(composerSlot) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    view.unmount();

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
          streamSession: async function* () {
            yield {
              type: "turn-completed",
              payload: {
                turn_index: 0,
                stop_reason: "end-turn",
                usage: { input_tokens: 3, output_tokens: 4, cached_tokens: 0, reasoning_tokens: 0 },
              },
            };
          },
        })}
      />,
    );

    fireEvent.click(await screen.findByText("Alpha"));
    expect(await screen.findByText("already said")).toBeInTheDocument();
    expect(shell()).toHaveAttribute("data-chat-stage", "thread");
    const model = screen.getByText("Active model: claude-opus");
    expect(shell().querySelector(".chat-header")?.contains(model)).toBe(false);
    expect(model.closest(".composer-extras")).not.toBeNull();
    expect(screen.getByTestId("usage")).toHaveTextContent("conversation 3 in / 4 out");
    expect(shell().querySelector(".chat-header")?.contains(screen.getByTestId("usage"))).toBe(true);
    expect(document.querySelector(".conversation-group-title")).toHaveTextContent("Today");
  });

  it("names the model as the catalog does, wherever the screen says which model it is", async () => {
    render(
      <App
        client={makeClient({
          listSessions: async () => [session()],
          listModels: async () => [{ id: "claude-opus", label: "Claude Opus" }],
        })}
      />,
    );
    fireEvent.click(await screen.findByText("Alpha"));

    expect(await screen.findByText("Active model: Claude Opus")).toBeInTheDocument();
    expect(document.querySelector(".run-state-model")).toHaveTextContent("Claude Opus");
    expect(document.querySelector(".inspection-foot-model")).toHaveTextContent("Claude Opus");
    expect(document.body.textContent).not.toContain("claude-opus");
  });

  it("keeps run controls reachable while the standing header text is reduced", async () => {
    expect(webStyles).toContain('.chat-header .status[data-status="idle"]');
    expect(webStyles).toContain('.chat-header .status[data-status="terminated"]');
    expect(webStyles).toContain(".chat-header .action-label");
    expect(webStyles).not.toContain('data-status="running"');
    expect(webStyles).not.toContain('data-status="error"');
    expect(webStyles).toContain('.shell[data-chat-stage="empty"] .chat-column');
    expect(webStyles).toContain("justify-content: center");
    expect(presentationStyles).toMatch(/\.conversation-group-title\s*\{[^}]*text-transform:\s*uppercase/);
    const narrowHeader = "@media (max-width: 768px)";
    const narrowStart = presentationStyles.indexOf(narrowHeader);
    if (narrowStart < 0) throw new Error("narrow layout rule is missing");
    let depth = 0;
    let narrowEnd = -1;
    for (let index = presentationStyles.indexOf("{", narrowStart); index < presentationStyles.length; index += 1) {
      const token = presentationStyles[index];
      if (token === "{") depth += 1;
      else if (token === "}") {
        depth -= 1;
        if (depth === 0) {
          narrowEnd = index + 1;
          break;
        }
      }
    }
    if (narrowEnd < 0) throw new Error("narrow layout rule is unclosed");
    const narrow = presentationStyles.slice(narrowStart, narrowEnd);
    expect(narrow).toContain(".chat-header-main .active-model");
    expect(narrow).not.toMatch(/(?:^|,)\s*\.active-model\b/);

    render(<App client={makeClient()} />);
    const idle = await screen.findByRole("status");
    expect(idle).toHaveAttribute("data-status", "idle");
    expect(idle).toHaveTextContent("Idle");
    expect(shell().querySelector(".chat-header .chat-title")).toHaveTextContent("New conversation");
    expect(screen.getByRole("button", { name: "Inspect" }).querySelector(".action-label")).toHaveTextContent("Inspect");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();

    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("status")).toHaveAttribute("data-status", "running");
    expect(screen.getByRole("status")).toHaveTextContent("Running");
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();

    const failing = makeClient({
      listSessions: async () => [session({ model: undefined })],
      streamSession: async function* () {
        throw new Error("stream lost");
      },
    });
    const failed = render(<App client={failing} />);
    fireEvent.click(await screen.findByText("Alpha"));
    await waitFor(() => expect(failed.container.querySelector(".status")).toHaveAttribute("data-status", "error"));
    expect(failed.container.querySelector(".status")).toHaveTextContent("Disconnected");
  });
});
