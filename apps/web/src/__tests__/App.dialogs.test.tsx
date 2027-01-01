// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { RawEvent } from "../api/types";
import { App } from "../App";

const sourcePath = decodeURIComponent(import.meta.url.replace(/^file:\/\//, "")).replace(/^\/([A-Za-z]:)/, "$1");
const sourceDir = sourcePath.slice(0, Math.max(sourcePath.lastIndexOf("/"), sourcePath.lastIndexOf("\\")));
const webStyles = readFileSync(`${sourceDir}/../styles.css`, "utf8");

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

function send(text: string) {
  const input = screen.getByLabelText("prompt");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.submit(input.closest("form")!);
}

const asked = (prompt: string, options: string[]): RawEvent => ({
  type: "question-asked",
  payload: { request_id: "q1", questions: [{ text: prompt, options }] },
});

const PLAN = "Approve this plan?\n\n1. Read the config\n2. Edit the file\n3. Run the tests";

describe("web dialogs", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  describe("slash commands (#47)", () => {
    it("opens the inspection panel from the palette entry and creates no conversation", async () => {
      const openSession = vi.fn().mockResolvedValue({ session_id: "s1" });
      const submit = vi.fn().mockResolvedValue({});
      render(<App client={clientWith([], { openSession, submit, inspectSkills: async () => ({ skills: [], problems: [] }), inspectTools: async () => [], inspectMcp: async () => [], inspectMemory: async () => [] })} />);

      send("/insp");

      const toggle = screen.getByRole("button", { name: "Inspect" });
      await waitFor(() => expect(toggle).toHaveAttribute("aria-pressed", "true"));
      expect(openSession).not.toHaveBeenCalled();
      expect(submit).not.toHaveBeenCalled();
      expect((screen.getByLabelText("prompt") as HTMLTextAreaElement).value).toBe("");

      send("/insp");
      await waitFor(() => expect(toggle).toHaveAttribute("aria-pressed", "false"));
      expect(openSession).not.toHaveBeenCalled();
    });

    it("does not send /compact: it says the command is not available and keeps the text", async () => {
      const openSession = vi.fn().mockResolvedValue({ session_id: "s1" });
      const submit = vi.fn().mockResolvedValue({});
      render(<App client={clientWith([], { openSession, submit })} />);

      send("/compact");

      expect(await screen.findByText(/\/compact is not available on the web app/)).toBeInTheDocument();
      expect((screen.getByLabelText("prompt") as HTMLTextAreaElement).value).toBe("/compact");
      expect(openSession).not.toHaveBeenCalled();
      expect(submit).not.toHaveBeenCalled();
    });
  });

  describe("single choice (#51)", () => {
    it("draws a plan approval as one choice: approve or reject, never both", async () => {
      const answerQuestion = vi.fn().mockResolvedValue(undefined);
      render(<App client={clientWith([asked(PLAN, ["approve", "reject"])], { answerQuestion })} />);
      send("go");

      const dialog = await screen.findByTestId("question");
      expect(within(dialog).queryAllByRole("checkbox")).toHaveLength(0);
      const approve = within(dialog).getByRole("radio", { name: "approve" }) as HTMLInputElement;
      const reject = within(dialog).getByRole("radio", { name: "reject" }) as HTMLInputElement;
      expect(within(dialog).getByRole("radiogroup")).toBeInTheDocument();
      expect(dialog).toHaveTextContent("Choose one");

      fireEvent.click(approve);
      fireEvent.click(reject);
      expect(approve.checked).toBe(false);
      expect(reject.checked).toBe(true);

      fireEvent.click(within(dialog).getByRole("button", { name: "Send" }));
      await waitFor(() => expect(answerQuestion).toHaveBeenCalledWith("s1", "q1", ["reject"]));
    });

    it("draws a single-choice ask_user question as radio buttons", async () => {
      render(<App client={clientWith([asked("Which?", ["Weekly summary", "Monthly review"])])} />);
      send("go");

      const dialog = await screen.findByTestId("question");
      expect(within(dialog).queryAllByRole("checkbox")).toHaveLength(0);
      expect(within(dialog).getAllByRole("radio")).toHaveLength(2);
    });

    it("keeps the line breaks of the plan text", async () => {
      render(<App client={clientWith([asked(PLAN, ["approve", "reject"])])} />);
      send("go");

      const prompt = (await screen.findByTestId("question")).querySelector(".dock-prompt")!;
      expect(prompt.textContent).toBe(PLAN);
      const rules = [...webStyles.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^}]*)\}/g)]
        .filter((match) => match[1].trim().split(/\s*,\s*/).includes(".dock-prompt"))
        .map((match) => match[2])
        .join("\n");
      expect(rules).toMatch(/white-space:\s*pre-wrap/);
    });
  });

  describe("Escape on a question (#103)", () => {
    it("leaves the question on screen and answerable: the run is still waiting for it", async () => {
      const answerQuestion = vi.fn().mockResolvedValue(undefined);
      render(<App client={clientWith([asked("Which?", ["A", "B"])], { answerQuestion })} />);
      send("go");

      const dialog = await screen.findByTestId("question");
      fireEvent.keyDown(dialog, { key: "Escape" });

      // Not answered, and not gone: the question stays on the page, as a line that opens it again.
      expect(answerQuestion).not.toHaveBeenCalled();
      expect(screen.getByText("Which?")).toBeInTheDocument();
      const waiting = await screen.findByTestId("question-waiting");
      expect(waiting).toHaveTextContent("The run is waiting for your answer.");
      expect(within(waiting).getByRole("button", { name: "Stop run" })).toBeInTheDocument();

      fireEvent.click(within(waiting).getByRole("button", { name: "Answer the question" }));
      const reopened = await screen.findByTestId("question");
      fireEvent.click(within(reopened).getByRole("radio", { name: "B" }));
      fireEvent.click(within(reopened).getByRole("button", { name: "Send" }));
      await waitFor(() => expect(answerQuestion).toHaveBeenCalledWith("s1", "q1", ["B"]));
    });

    it("can still be stopped after it is closed", async () => {
      const cancel = vi.fn().mockResolvedValue(undefined);
      render(<App client={clientWith([asked("Which?", ["A", "B"])], { cancel })} />);
      send("go");

      fireEvent.keyDown(await screen.findByTestId("question"), { key: "Escape" });
      fireEvent.click(within(await screen.findByTestId("question-waiting")).getByRole("button", { name: "Stop run" }));

      await waitFor(() => expect(cancel).toHaveBeenCalled());
    });
  });
});
