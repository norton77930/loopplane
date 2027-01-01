// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import { App } from "../App";

const sourcePath = decodeURIComponent(import.meta.url.replace(/^file:\/\//, "")).replace(
  /^\/([A-Za-z]:)/,
  "$1",
);
const sourceDir = sourcePath.slice(0, Math.max(sourcePath.lastIndexOf("/"), sourcePath.lastIndexOf("\\")));
const presentationStyles = readFileSync(
  `${sourceDir}/../../../../packages/cowork-presentation/src/styles.css`,
  "utf8",
);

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
    listModels: async () => [],
    uploadFile: async () => ({ reference: "r", name: "f" }),
    ...overrides,
  } as unknown as ApiClient;
}

describe("App column calm", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("keeps account controls in the icon rail and the greeting free of an instruction line", async () => {
    render(<App client={makeClient()} />);
    const rail = await screen.findByRole("navigation", { name: "Main navigation" });
    const header = document.querySelector(".chat-header");
    if (!header) throw new Error("conversation header missing");

    const settings = screen.getByRole("button", { name: "Settings" });
    const language = screen.getByLabelText("language");
    const theme = screen.getByRole("button", { name: /^toggle theme/ });
    const inspect = screen.getByRole("button", { name: "Inspect" });
    expect(rail.contains(settings)).toBe(true);
    expect(rail.contains(language)).toBe(true);
    expect(rail.contains(theme)).toBe(true);
    expect(header.contains(settings)).toBe(false);
    expect(header.contains(language)).toBe(false);
    expect(header.contains(theme)).toBe(false);
    expect(header.contains(inspect)).toBe(true);

    expect(screen.getByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
    expect(screen.queryByText(/attach a file/i)).not.toBeInTheDocument();
    expect(screen.getByText("Ask a question, or tell me what you want done.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Summarize the attached file" })).toBeNull();
    expect(document.querySelector(".example-chip")).toBeNull();
  });

  it("shows a running turn and opens a tool line into a frame", async () => {
    // A tool entry is a bordered card in the activity column, open or closed.
    expect(presentationStyles).toMatch(/\.tool-card \{[^}]*border:\s*1px solid/);

    render(
      <App
        client={makeClient({
          listSessions: async () => [
            {
              session_id: "s1",
              label: "Alpha",
              last_active_at: new Date().toISOString(),
              created_at: new Date().toISOString(),
              starred: false,
            },
          ],
          messages: async () => ({
            open: true,
            running: false,
            stored: true,
            items: [
              { position: 2, recorded_at: "2026-12-18T01:00:00Z", role: "user", blocks: [{ kind: "text", text: "say it" }] },
              {
                position: 3,
                recorded_at: "2026-12-18T01:00:01Z",
                role: "assistant",
                blocks: [{ kind: "tool-call", call_id: "c1", tool_name: "echo", input: {} }],
              },
              { position: 4, recorded_at: "2026-12-18T01:00:02Z", ended: "unrecoverable-error", turns_taken: 1 },
            ],
          }),
          streamSession: async function* () {
            yield {
              type: "turn-completed",
              payload: {
                turn_index: 0,
                stop_reason: "end-turn",
                usage: { input_tokens: 2, output_tokens: 3, cached_tokens: 0, reasoning_tokens: 0 },
              },
            };
          },
        })}
      />,
    );

    fireEvent.click(await screen.findByText("Alpha"));
    const tool = await screen.findByTestId("tool-card");
    expect(tool).toHaveAttribute("data-open", "false");
    expect(tool.querySelector(".tool-detail")).toBeNull();
    expect(screen.getByText("echo")).toBeInTheDocument();
    // A call with no result in a conversation reopened from its record is not still running.
    expect(screen.getByText("Interrupted")).toBeInTheDocument();
    expect(screen.getByTestId("usage")).toHaveTextContent("conversation 2 in / 3 out");

    fireEvent.click(screen.getByRole("button", { name: /echo/ }));
    expect(tool).toHaveAttribute("data-open", "true");
    expect(screen.getByRole("region", { name: "echo tool details" })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("status")).toHaveAttribute("data-status", "running");
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();

    const failed = render(
      <App
        client={makeClient({
          listSessions: async () => [
            {
              session_id: "s2",
              label: "Beta",
              last_active_at: new Date().toISOString(),
              created_at: new Date().toISOString(),
              starred: false,
            },
          ],
          streamSession: async function* () {
            throw new Error("stream lost");
          },
        })}
      />,
    );
    fireEvent.click(await screen.findByText("Beta"));
    await waitFor(() =>
      expect(failed.container.querySelector(".status")).toHaveAttribute("data-status", "error"),
    );
  });
});
