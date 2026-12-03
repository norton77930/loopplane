// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { SessionTransport } from "../api/transport";
import type { RawEvent } from "../api/types";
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

const suggestion = "Summarize the result and propose next steps.";

function client(): ApiClient {
  return {
    listSessions: async () => [],
    listModels: async () => [],
    uploadFile: async () => ({ reference: "upload://unused", name: "unused" }),
  } as unknown as ApiClient;
}

describe("App transcript lines", () => {
  beforeEach(() => {
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("fills the composer from a sentence suggestion and dismisses another without sending", async () => {
    expect(presentationStyles).toMatch(/\.follow-up-item \{[^}]*border:\s*0/);
    expect(presentationStyles).not.toMatch(/\.follow-up-item \{[^}]*border-radius:\s*999px/);

    let finishRun!: () => void;
    const finished = new Promise<void>((resolve) => {
      finishRun = resolve;
    });
    const submit = vi.fn().mockImplementation(async () => {
      finishRun();
      return {};
    });
    const transport: SessionTransport = {
      mode: "rest_sse",
      openSession: async () => ({ session_id: "s1" }),
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        await finished;
        yield {
          type: "run-terminated",
          payload: { reason: "natural-completion", turns_taken: 1 },
        };
      },
      submit,
      answerApproval: async () => undefined,
      answerQuestion: async () => undefined,
      cancel: async () => undefined,
    };

    render(<App client={client()} transport={transport} />);
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "first" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const proposal = await screen.findByRole("button", { name: suggestion });
    expect(proposal.closest(".follow-up-item")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss suggestion" }));
    expect(screen.queryByRole("button", { name: suggestion })).not.toBeInTheDocument();
    expect(screen.getByLabelText("prompt")).not.toHaveValue(suggestion);
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("places a suggestion in the composer without sending it", async () => {
    let finishRun!: () => void;
    const finished = new Promise<void>((resolve) => {
      finishRun = resolve;
    });
    const submit = vi.fn().mockImplementation(async () => {
      finishRun();
      return {};
    });
    const transport: SessionTransport = {
      mode: "rest_sse",
      openSession: async () => ({ session_id: "s1" }),
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        await finished;
        yield {
          type: "run-terminated",
          payload: { reason: "natural-completion", turns_taken: 1 },
        };
      },
      submit,
      answerApproval: async () => undefined,
      answerQuestion: async () => undefined,
      cancel: async () => undefined,
    };

    render(<App client={client()} transport={transport} />);
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "first" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    fireEvent.click(await screen.findByRole("button", { name: suggestion }));
    expect(screen.getByLabelText("prompt")).toHaveValue(suggestion);
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("hides thinking text until the line is opened", async () => {
    expect(presentationStyles).toMatch(/\.reasoning-block \{[^}]*border:\s*0/);
    expect(presentationStyles).toMatch(
      /\.reasoning-block\[data-open="true"\] \{[^}]*border:\s*1px solid/,
    );

    const transport: SessionTransport = {
      mode: "rest_sse",
      openSession: async () => ({ session_id: "s1" }),
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        yield { type: "assistant-reasoning-increment", payload: { text: "let me think", turn_index: 0 } };
        yield { type: "assistant-output-increment", payload: { text: "hi there", turn_index: 0 } };
      },
      submit: async () => ({}),
      answerApproval: async () => undefined,
      answerQuestion: async () => undefined,
      cancel: async () => undefined,
    };

    render(<App client={client()} transport={transport} />);
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(screen.getByText("hi there")).toBeInTheDocument());
    const line = screen.getByRole("button", { name: /Thinking/ });
    expect(line).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("let me think")).not.toBeInTheDocument();
    const block = document.querySelector(".reasoning-block");
    expect(block).toHaveAttribute("data-open", "false");

    fireEvent.click(line);
    expect(block).toHaveAttribute("data-open", "true");
    expect(screen.getByRole("region", { name: "Reasoning details" })).toHaveTextContent("let me think");

    fireEvent.click(line);
    expect(screen.queryByText("let me think")).not.toBeInTheDocument();
  });
});
