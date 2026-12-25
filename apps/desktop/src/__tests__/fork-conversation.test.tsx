/**
 * Fork in the desktop (ADR 0029 D11, #152): the number of the record goes out, and the new
 * conversation opens; when none is made, the window says why. Through the real transport.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { DesktopApi } from "../sidecar";
import { SidecarTransport } from "../sidecar";

const UNFINISHED = "This answer is not finished yet, so no branch was made. Wait until it is, then try again.";
const FAILED = "No branch was made because of an error. This conversation is unchanged; try again.";

const PAST = [
  { role: "user", text: "What is in the notes?", position: 1 },
  { role: "assistant", text: "", position: 2 },
  { role: "user", text: "", position: 3 },
  { role: "assistant", text: "The notes list three errands.", position: 4 },
  { role: "user", text: "And tomorrow?", position: 6 },
  { role: "assistant", text: "Nothing is planned.", position: 7 },
];

function later<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => void (resolve = done));
  return { promise, resolve };
}

/** The parts of the desktop API the window uses here, answering as the sidecar does. */
function fakeRuntime(options: { fork?: () => Promise<unknown>; submit?: () => Promise<void> } = {}) {
  const forks: Array<[string, unknown, number]> = [];
  const histories: Record<string, Array<{ role: string; text: string; position: number }>> = {
    "s-old": [...PAST],
    "s-other": [{ role: "user", text: "Another question", position: 1 }],
    "s-fork": PAST.slice(0, 4),
  };
  const sessions = [
    { session_id: "s-old", title: "Errands", starred: false },
    { session_id: "s-other", title: "Other talk", starred: false },
  ];
  const opened: string[] = [];
  let handler: ((payload: unknown) => void) | null = null;
  let lists = 0;
  let current = "";
  const made = () => {
    sessions.unshift({ session_id: "s-fork", title: "Errands again", starred: false });
    return { session_id: "s-fork", source_session_id: "s-old" };
  };
  const api = {
    app: { status: async () => ({ ready: true }), shutdown: async () => ({ ok: true }), subscribeStatus: () => () => undefined },
    sessions: {
      list: async () => {
        lists += 1;
        return { sessions: [...sessions] };
      },
      history: async (sessionId: string) => ({ session_id: sessionId, entries: histories[sessionId] }),
      rename: async () => ({}),
      setStarred: async () => ({}),
      delete: async () => ({}),
      fork: async (sessionId: string, confirmation: unknown, sequence: number) => {
        forks.push([sessionId, confirmation, sequence]);
        return options.fork ? options.fork() : made();
      },
      createInteractive: async () => ({ session_id: "s-new", subscription_id: "sub-new" }),
      resumeInteractive: async ({ sessionId }: { sessionId: string }) => {
        opened.push(sessionId);
        current = sessionId;
        return { session_id: sessionId, subscription_id: `sub-${sessionId}` };
      },
      releaseInteractive: async () => ({ released: true }),
    },
    projects: { list: async () => ({ projects: [] }) },
    workspaces: { list: async () => ({ workspaces: [] }), probe: async () => ({ workspaces: [] }), revalidate: async () => ({}) },
    interaction: {
      submit: async (subscriptionId: string, input: { prompt: string }) => {
        histories[current]!.push({ role: "user", text: input.prompt.slice(0, 4096), position: 9 }, { role: "assistant", text: "Sure.", position: 10 });
        handler?.({ method: "runtime.event", params: { event: { type: "assistant-output-increment", payload: { text: "Sure.", turn_index: 0 } } } });
        await options.submit?.();
        return { accepted: true, subscription_id: subscriptionId, session_id: current, termination_reason: "natural-completion", turns_taken: 1 };
      },
      cancel: async () => ({}),
      answerApproval: async () => ({}),
      answerQuestion: async () => ({}),
      subscribe: (_: string, next: (payload: unknown) => void) => {
        handler = next;
        return () => void (handler = null);
      },
    },
  };
  return { transport: new SidecarTransport(api as unknown as DesktopApi), forks, opened, made, lists: () => lists };
}

async function openErrands(transport: SidecarTransport) {
  render(
    <DesktopI18nProvider>
      <App transport={transport} />
    </DesktopI18nProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /Errands/ }));
  await screen.findByText("Nothing is planned.");
}
const say = (text: string) => {
  fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
};
const messageOf = (text: string) => within(screen.getByText(text).closest<HTMLElement>(".message")!);
const forkAt = (text: string) => fireEvent.click(messageOf(text).getByRole("button", { name: "Fork" }));
/** In the list; an open conversation has a tab of the same name. */
const row = async (title: string) =>
  (await screen.findByText(title, { selector: ".conversation-title" })).closest<HTMLElement>("button")!;
/** As the bridge passes a refusal on: only the end of the message names it. */
const refused = async () => {
  throw new Error("Error invoking remote method 'session.fork': Error: desktop.error.fork_refused");
};
const notice = () => screen.findByTestId("conversation-fork-failed");

describe("Fork in the transcript", () => {
  afterEach(() => localStorage.clear());

  it("sends the number of the record and opens the new conversation", async () => {
    const runtime = fakeRuntime();
    await openErrands(runtime.transport);
    forkAt("The notes list three errands.");

    await waitFor(() => expect(screen.queryByText("Nothing is planned.")).toBeNull());
    expect(await screen.findByText("The notes list three errands.")).toBeInTheDocument();
    expect(runtime.forks).toEqual([["s-old", true, 4]]);
    expect(runtime.opened).toEqual(["s-old", "s-fork"]);
    expect(await row("Errands again")).toHaveAttribute("aria-current", "true");
  });

  it("finds the number of a message that was sent here", async () => {
    const runtime = fakeRuntime({ fork: refused });
    await openErrands(runtime.transport);
    say("And on Friday?");
    await screen.findByText("Sure.");
    await waitFor(() => expect(messageOf("Sure.").getByRole("button", { name: "Fork" })).toBeInTheDocument());
    forkAt("Sure.");

    await waitFor(() => expect(runtime.forks).toEqual([["s-old", true, 9]]));
  });

  it("finds it also for a message longer than the history gives", async () => {
    const runtime = fakeRuntime({ fork: refused });
    await openErrands(runtime.transport);
    say("long ".repeat(1000).trim());
    await screen.findByText("Sure.");
    await waitFor(() => expect(messageOf("Sure.").getByRole("button", { name: "Fork" })).toBeInTheDocument());
    forkAt("Sure.");

    await waitFor(() => expect(runtime.forks).toEqual([["s-old", true, 9]]));
  });

  it.each([
    ["a message", "And on Friday?", "Sure."],
    ["a command", "/help", "The command could not be answered."],
  ])("leaves the person where they wrote %s meanwhile, also when it is answered", async (_, text, answered) => {
    const answer = later<unknown>();
    const runtime = fakeRuntime({ fork: () => answer.promise });
    await openErrands(runtime.transport);
    forkAt("The notes list three errands.");
    say(text);
    const reply = await screen.findByText(answered);
    // A run that is over; a command starts none.
    await waitFor(() => expect(screen.getByLabelText("LoopPlane smoke prompt")).toBeEnabled());
    await act(async () => answer.resolve(runtime.made()));

    await row("Errands again");
    expect(reply).toBeInTheDocument();
    expect(runtime.opened).not.toContain("s-fork");
  });

  it("asks once for two clicks", async () => {
    const answer = later<unknown>();
    const runtime = fakeRuntime({ fork: () => answer.promise });
    await openErrands(runtime.transport);
    forkAt("The notes list three errands.");
    forkAt("The notes list three errands.");
    await act(async () => answer.resolve(runtime.made()));
    await waitFor(() => expect(runtime.opened).toContain("s-fork"));

    expect(runtime.forks).toHaveLength(1);
  });

  it("only reads the lists again while a run is active", async () => {
    const end = later<void>();
    const runtime = fakeRuntime({ submit: () => end.promise });
    await openErrands(runtime.transport);
    say("And on Friday?");
    await screen.findByText("Sure.");
    expect(messageOf("Sure.").queryByRole("button", { name: "Fork" })).toBeNull();
    forkAt("The notes list three errands.");

    expect(await row("Errands again")).not.toHaveAttribute("aria-current");
    expect(screen.getByText("Sure.")).toBeInTheDocument();
    await act(async () => end.resolve());
    await waitFor(() => expect(messageOf("Sure.").getByRole("button", { name: "Fork" })).toBeInTheDocument());
    expect(runtime.opened).not.toContain("s-fork");
  });

  it("leaves the person where they went meanwhile", async () => {
    const answer = later<unknown>();
    const runtime = fakeRuntime({ fork: () => answer.promise });
    await openErrands(runtime.transport);
    forkAt("The notes list three errands.");
    fireEvent.click(await row("Other talk"));
    await screen.findByText("Another question");
    await act(async () => answer.resolve(runtime.made()));

    await row("Errands again");
    expect(screen.getByText("Another question")).toBeInTheDocument();
    expect(runtime.opened).not.toContain("s-fork");
  });

  it.each([
    ["refused", refused, UNFINISHED],
    ["failed", async () => Promise.reject(new Error("desktop.error.internal_failure")), FAILED],
  ])("says that no branch was made when it is %s, until the next message", async (_, fork, words) => {
    const runtime = fakeRuntime({ fork });
    await openErrands(runtime.transport);
    forkAt("The notes list three errands.");

    expect(await notice()).toHaveTextContent(words);
    expect(screen.getByText("Nothing is planned.")).toBeInTheDocument();
    say("And on Friday?");
    await waitFor(() => expect(screen.queryByTestId("conversation-fork-failed")).toBeNull());
  });
});

describe("Fork in the list", () => {
  afterEach(() => localStorage.clear());

  const forkRow = async () => {
    const item = within((await row("Errands")).closest<HTMLElement>("li")!);
    fireEvent.click(item.getByRole("button", { name: /^Fork/ }));
  };

  it("copies the whole conversation and opens the new one", async () => {
    const runtime = fakeRuntime();
    await openErrands(runtime.transport);
    await forkRow();

    await waitFor(() => expect(runtime.opened).toEqual(["s-old", "s-fork"]));
    expect(runtime.forks).toEqual([["s-old", true, 0]]);
  });

  it("says when none was made", async () => {
    const runtime = fakeRuntime({ fork: refused });
    await openErrands(runtime.transport);
    await forkRow();

    expect(await notice()).toHaveTextContent(UNFINISHED);
  });
});
