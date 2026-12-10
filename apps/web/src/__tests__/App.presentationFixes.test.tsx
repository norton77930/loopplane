// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import type { RawEvent, SessionSummary } from "../api/types";
import { App } from "../App";
import { I18nProvider } from "../i18n/i18n";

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
    listModels: async () => [],
    uploadFile: async () => ({ reference: "r", name: "f" }),
    renameSession: async () => undefined,
    ...overrides,
  } as unknown as ApiClient;
}

beforeEach(() => {
  localStorage.clear();
  window.matchMedia = vi.fn().mockReturnValue({
    matches: false,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }) as unknown as typeof window.matchMedia;
});

describe("Log out lives inside the app shell (F2)", () => {
  it("renders Log out in the icon rail and calls the handler", async () => {
    const onLogout = vi.fn();
    render(<App client={makeClient()} onLogout={onLogout} />);

    const rail = await screen.findByRole("navigation", { name: "Main navigation" });
    const logout = within(rail).getByRole("button", { name: "Log out" });
    expect(document.querySelector(".shell")?.contains(logout)).toBe(true);
    fireEvent.click(logout);

    expect(onLogout).toHaveBeenCalledTimes(1);
  });

  it("offers no Log out when the host wires no handler", async () => {
    render(<App client={makeClient()} />);
    await screen.findByRole("navigation", { name: "Main navigation" });

    expect(screen.queryByRole("button", { name: "Log out" })).toBeNull();
  });
});

describe("zh-TW is complete (F3)", () => {
  const ENGLISH =
    /Log out|Attach|Fork|Run ended|natural-completion|Summarize the attached file|Explain what this project does|List the available tools/;

  it("translates Log out, the example prompts and Attach in the empty state", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <App client={makeClient()} onLogout={() => undefined} />
      </I18nProvider>,
    );

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "登出" })).toBeInTheDocument(),
    );
    expect(document.body.textContent ?? "").not.toMatch(ENGLISH);
    expect(document.querySelectorAll("button.example-line")).toHaveLength(3);
  });

  it("translates Fork and the run-end line after a finished turn", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const client = makeClient({
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        yield { type: "assistant-output-increment", payload: { text: "an answer", turn_index: 0 } };
        yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } };
      },
    });
    render(
      <I18nProvider>
        <App client={client} onLogout={() => undefined} />
      </I18nProvider>,
    );

    fireEvent.change(screen.getByLabelText(/^(prompt|輸入訊息)$/), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: /傳送/ }));

    await screen.findByText("an answer");
    await waitFor(() => expect(document.querySelector(".terminated-marker")).not.toBeNull());
    const marker = document.querySelector(".terminated-marker")?.textContent ?? "";
    expect(marker).not.toMatch(/Run ended|natural-completion|turn/);
    expect(marker).toContain("執行已結束");
    expect(screen.getAllByText("分支").length).toBeGreaterThan(0);
    expect(screen.queryByText("Fork")).toBeNull();
  });
});

describe("empty state (F6)", () => {
  it("puts an example prompt into the composer instead of sending it", async () => {
    const openSession = vi.fn().mockResolvedValue({ session_id: "s1" });
    render(<App client={makeClient({ openSession })} />);

    fireEvent.click(await screen.findByRole("button", { name: "Explain what this project does" }));

    await waitFor(() =>
      expect(screen.getByLabelText(/^(prompt|輸入訊息)$/)).toHaveValue("Explain what this project does"),
    );
    expect(openSession).not.toHaveBeenCalled();
  });

  it("styles the prompts as bordered buttons on the composer's column", () => {
    expect(webStyles).toMatch(/\.example-line\s*\{[^}]*border:\s*1px solid/);
    expect(webStyles).toMatch(/\.example-line:hover\s*\{[^}]*border-color/);
    expect(webStyles).toMatch(
      /\.shell\[data-chat-stage="empty"\] \.messages\s*\{[^}]*flex:\s*1 1 auto/,
    );
    expect(webStyles).toMatch(
      /\.shell\[data-chat-stage="empty"\] \.empty-state\s*\{[^}]*width:\s*min\(calc\(var\(--conversation-max-width\) - 2 \* var\(--shell-gutter\)\), 100%\)/,
    );
  });
});

describe("session rows (F5)", () => {
  it("marks only the open conversation with aria-current=true", async () => {
    const client = makeClient({
      listSessions: async () => [
        session({ session_id: "s1", label: "Alpha" }),
        session({ session_id: "s2", label: "Beta" }),
      ],
    });
    render(<App client={client} />);

    fireEvent.click(await screen.findByRole("button", { name: "Beta" }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Beta" })).toHaveAttribute("aria-current", "true"),
    );
    expect(screen.getByRole("button", { name: "Alpha" })).not.toHaveAttribute(
      "aria-current",
      "true",
    );
  });

  it("styles rows as list items, not input-like boxes, with a distinct active style", () => {
    expect(presentationStyles).toMatch(
      /\.conversation-open\s*\{[^}]*border:\s*1px solid transparent[^}]*background:\s*none/,
    );
    expect(presentationStyles).toMatch(
      /\.conversation-open\[aria-current="true"\]\s*\{[^}]*background:\s*var\(--accent-soft\)/,
    );
  });
});

describe("settings layout (F7)", () => {
  it("keeps a hidden conversation view out of the layout so settings get the full width", () => {
    expect(webStyles).toMatch(/\.conversation-view\[hidden\]\s*\{[^}]*display:\s*none/);
  });

  it("shows disabled capability fields as disabled", () => {
    expect(webStyles).toMatch(
      /\.capability-form textarea:disabled[^{]*\{[^}]*cursor:\s*not-allowed/,
    );
  });
});
