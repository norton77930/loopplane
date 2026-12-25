import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { RawEvent } from "../api/types";
import { App } from "../App";

function clientWith(events: RawEvent[], overrides: Record<string, unknown> = {}): ApiClient {
  return {
    openSession: async () => ({ session_id: "s1" }),
    streamSession: async function* () {
      for (const event of events) yield event;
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

async function start(client: ApiClient) {
  render(<App client={client} />);
  fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "go" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

const toolStarted = (name: string, input: Record<string, unknown> = {}): RawEvent => ({
  type: "tool-call-started",
  payload: { call_id: "c1", tool_name: name, input },
});

describe("what the user decided stays on the page", () => {
  beforeEach(() => {
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("lists the tool input in the approval dialog, and a denial reads as the user's own on the row", async () => {
    const answerApproval = vi.fn().mockResolvedValue(undefined);
    await start(
      clientWith(
        [
          toolStarted("publish_note", { title: "Weekly summary", audience: "whole team" }),
          {
            type: "approval-requested",
            payload: {
              request_id: "r1",
              call_id: "c1",
              tool_name: "publish_note",
              input_summary: "title='Weekly summary', audience='whole team'",
            },
          },
        ],
        { answerApproval },
      ),
    );

    const dialog = await screen.findByTestId("approval");
    expect(within(dialog).getByText("title").nextSibling).toHaveTextContent("Weekly summary");
    expect(within(dialog).getByText("audience").nextSibling).toHaveTextContent("whole team");

    fireEvent.click(within(dialog).getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(answerApproval).toHaveBeenCalledWith("s1", "r1", { allow: false }));
    await waitFor(() => expect(screen.queryByTestId("approval")).toBeNull());
    expect(document.querySelector(".tool-status")).toHaveTextContent("Denied by you");
  });

  it("shows the answer on the row of the tool that asked", async () => {
    const answerQuestion = vi.fn().mockResolvedValue(undefined);
    await start(
      clientWith(
        [
          toolStarted("ask_user", { questions: [] }),
          {
            type: "question-asked",
            payload: { request_id: "q1", questions: [{ text: "Which?", options: ["Weekly summary", "Monthly review"] }] },
          },
        ],
        { answerQuestion },
      ),
    );

    const dialog = await screen.findByTestId("question");
    expect(within(dialog).getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("radio", { name: "Weekly summary" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Send" }));

    await waitFor(() => expect(answerQuestion).toHaveBeenCalledWith("s1", "q1", ["Weekly summary"]));
    await waitFor(() => expect(screen.queryByTestId("question")).toBeNull());
    expect(document.querySelector(".tool-status")).toHaveTextContent("You answered: Weekly summary");
  });
});
