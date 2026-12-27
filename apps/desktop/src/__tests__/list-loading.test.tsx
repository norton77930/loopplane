/**
 * The conversation list and the folder block while they are being read (#107):
 * no answer yet, or a failed read, is never told as "there is nothing". Each
 * list stands alone, and an older answer never replaces a newer one.
 */

import { act, render, screen } from "@testing-library/react";

import { App } from "../App";
import { SessionSidebar } from "../components/SessionSidebar";
import { DesktopI18nProvider } from "../i18n";
import type { SessionSummaryView, SidecarTransport, WorkspaceView } from "../sidecar";

const LOADING = "Loading conversations…";
const UNREAD = "Conversations could not be read";
const NONE = "No conversations yet";
const FOLDERS_LOADING = "Loading folders…";
const FOLDERS_UNREAD = "Folders could not be read";
const NO_FOLDERS = "No folders bound";

const chat = (id: string, title: string): SessionSummaryView => ({ session_id: id, title, starred: false });
const folder = (id: string, label: string): WorkspaceView => ({
  id,
  label,
  availability: "available",
  actions: [],
});

/** Requests for one list, each answered by the test. */
function requests<T>() {
  const asked: Array<{ answer: (rows: T[]) => Promise<void>; fail: () => Promise<void> }> = [];
  const list = () =>
    new Promise<T[]>((resolve, reject) => {
      asked.push({
        answer: (rows) => act(async () => resolve(rows)),
        fail: () => act(async () => reject(new Error("desktop.error.unavailable"))),
      });
    });
  return { list, asked };
}

/** The app over a transport whose two lists the test answers; `runtime` sends main's word. */
async function mount() {
  const chats = requests<SessionSummaryView>();
  const folders = requests<WorkspaceView>();
  const handle: { emit: (event: unknown) => void } = { emit: () => undefined };
  (window as unknown as { loopplaneDesktop: unknown }).loopplaneDesktop = {
    app: {
      subscribeStatus: (next: (event: unknown) => void) => {
        handle.emit = next;
        return () => undefined;
      },
    },
  };
  const transport = {
    run: async function* () {},
    cancel: () => undefined,
    status: async () => ({ ready: true }),
    dispose: async () => undefined,
    listSessions: chats.list,
    listWorkspaces: folders.list,
    setDraft: () => undefined,
    clearDraft: () => undefined,
    resetConnection: () => undefined,
    activeSessionId: null,
    activeSubscriptionId: null,
  } as unknown as SidecarTransport;
  await act(async () => {
    render(
      <DesktopI18nProvider>
        <App transport={transport} />
      </DesktopI18nProvider>,
    );
  });
  const runtime = (params: Record<string, unknown>) =>
    act(async () => handle.emit({ method: "runtime.state", params }));
  return { chats: chats.asked, folders: folders.asked, runtime };
}

const chatList = () => screen.getByTestId("session-list");
const folderList = () => screen.getByTestId("workspace-list");

afterEach(() => {
  localStorage.clear();
  delete (window as unknown as { loopplaneDesktop?: unknown }).loopplaneDesktop;
});

describe("the lists before and after their first answer (#107)", () => {
  it("say they are loading, not that there is nothing, until each is answered", async () => {
    const { chats, folders } = await mount();

    expect(chatList()).toHaveTextContent(LOADING);
    expect(chatList()).not.toHaveTextContent(NONE);
    expect(folderList()).toHaveTextContent(FOLDERS_LOADING);
    expect(folderList()).not.toHaveTextContent(NO_FOLDERS);

    await chats[0]!.answer([]);
    expect(chatList()).toHaveTextContent(NONE);
    expect(chatList()).not.toHaveTextContent(LOADING);
    expect(folderList()).toHaveTextContent(FOLDERS_LOADING);

    await folders[0]!.answer([]);
    expect(folderList()).toHaveTextContent(NO_FOLDERS);
    expect(folderList()).not.toHaveTextContent(FOLDERS_LOADING);
  });

  it("say it in Traditional Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    const { chats, folders } = await mount();

    expect(chatList()).toHaveTextContent("正在載入對話…");
    expect(folderList()).toHaveTextContent("正在載入資料夾…");

    await chats[0]!.fail();
    await folders[0]!.fail();
    expect(chatList()).toHaveTextContent("無法讀取對話");
    expect(folderList()).toHaveTextContent("無法讀取資料夾");
  });

  it("announces the loading and failed lines politely", async () => {
    const { chats } = await mount();
    const announced = () =>
      screen.getAllByRole("status").map((element) => element.textContent);

    expect(announced()).toEqual(expect.arrayContaining([LOADING, FOLDERS_LOADING]));
    await chats[0]!.fail();
    expect(announced()).toContain(UNREAD);
  });

  it("says the conversations could not be read, and still shows the folders", async () => {
    const { chats, folders } = await mount();

    await chats[0]!.fail();
    expect(chatList()).toHaveTextContent(UNREAD);
    expect(chatList()).not.toHaveTextContent(NONE);
    expect(chatList()).not.toHaveTextContent(LOADING);

    await folders[0]!.answer([folder("w1", "notes")]);
    expect(folderList()).toHaveTextContent("notes");
    expect(folderList()).not.toHaveTextContent(FOLDERS_UNREAD);
  });

  it("says the folders could not be read, and still shows the conversations", async () => {
    const { chats, folders } = await mount();

    await folders[0]!.fail();
    expect(folderList()).toHaveTextContent(FOLDERS_UNREAD);
    expect(folderList()).not.toHaveTextContent(NO_FOLDERS);

    await chats[0]!.answer([chat("s1", "Fix the build")]);
    expect(chatList()).toHaveTextContent("Fix the build");
    expect(chatList()).not.toHaveTextContent(UNREAD);
  });
});

describe("reading the lists again (#107)", () => {
  async function mountRead() {
    const app = await mount();
    await app.chats[0]!.answer([chat("s1", "Fix the build")]);
    await app.folders[0]!.answer([folder("w1", "notes")]);
    return app;
  }

  it("keeps the rows when a later read fails, and a successful one clears the line", async () => {
    const { chats, folders, runtime } = await mountRead();

    await runtime({ state: "ready" });
    await chats[1]!.fail();
    await folders[1]!.fail();
    expect(chatList()).toHaveTextContent("Fix the build");
    expect(chatList()).toHaveTextContent(UNREAD);
    expect(folderList()).toHaveTextContent("notes");
    expect(folderList()).toHaveTextContent(FOLDERS_UNREAD);

    await runtime({ state: "ready" });
    await chats[2]!.answer([chat("s2", "Read the log")]);
    await folders[2]!.answer([folder("w2", "docs")]);
    expect(chatList()).toHaveTextContent("Read the log");
    expect(chatList()).not.toHaveTextContent(UNREAD);
    expect(folderList()).toHaveTextContent("docs");
    expect(folderList()).not.toHaveTextContent(FOLDERS_UNREAD);
  });

  it("does not say loading while an empty list is read again", async () => {
    const { chats, folders, runtime } = await mount();
    await chats[0]!.answer([]);
    await folders[0]!.answer([]);

    await runtime({ state: "ready" });
    expect(chats).toHaveLength(2);
    expect(chatList()).toHaveTextContent(NONE);
    expect(chatList()).not.toHaveTextContent(LOADING);
    expect(folderList()).toHaveTextContent(NO_FOLDERS);
    expect(folderList()).not.toHaveTextContent(FOLDERS_LOADING);
  });

  it("does not let an older answer replace a newer one", async () => {
    const { chats, folders, runtime } = await mount();
    await runtime({ state: "ready" });

    await chats[1]!.answer([chat("s2", "Newer")]);
    await folders[1]!.answer([folder("w2", "newer-folder")]);
    await chats[0]!.answer([chat("s1", "Older")]);
    await folders[0]!.answer([folder("w1", "older-folder")]);

    expect(chatList()).toHaveTextContent("Newer");
    expect(chatList()).not.toHaveTextContent("Older");
    expect(folderList()).toHaveTextContent("newer-folder");
    expect(folderList()).not.toHaveTextContent("older-folder");
  });

  it("ignores the failure of an older request", async () => {
    const { chats, folders, runtime } = await mount();
    await runtime({ state: "ready" });

    await chats[0]!.fail();
    await folders[0]!.fail();
    expect(chatList()).toHaveTextContent(LOADING);
    expect(folderList()).toHaveTextContent(FOLDERS_LOADING);

    await chats[1]!.answer([chat("s1", "Fix the build")]);
    await folders[1]!.answer([]);
    expect(chatList()).toHaveTextContent("Fix the build");
    expect(chatList()).not.toHaveTextContent(UNREAD);
    expect(folderList()).toHaveTextContent(NO_FOLDERS);
  });

  it("does not let an older answer clear a newer failure", async () => {
    const { chats, runtime } = await mount();
    await runtime({ state: "ready" });

    await chats[1]!.fail();
    await chats[0]!.answer([chat("s1", "Older")]);

    expect(chatList()).toHaveTextContent("Older");
    expect(chatList()).toHaveTextContent(UNREAD);
  });

  it("keeps the shown lists over a runtime restart until the new answer", async () => {
    const { chats, folders, runtime } = await mountRead();

    await runtime({ state: "failed", recovery: "restart_runtime" });
    await runtime({ state: "ready" });
    expect(chatList()).toHaveTextContent("Fix the build");
    expect(chatList()).not.toHaveTextContent(LOADING);
    expect(folderList()).toHaveTextContent("notes");

    await chats[1]!.answer([chat("s2", "After the restart")]);
    await folders[1]!.answer([folder("w1", "notes")]);
    expect(chatList()).toHaveTextContent("After the restart");
    expect(chatList()).not.toHaveTextContent("Fix the build");
  });

  it("stops saying loading when the runtime fails first, and says it again for the new one", async () => {
    const { chats, folders, runtime } = await mount();

    await runtime({ state: "failed", recovery: "restart_runtime" });
    expect(chatList()).toHaveTextContent(UNREAD);
    expect(chatList()).not.toHaveTextContent(LOADING);
    expect(folderList()).toHaveTextContent(FOLDERS_UNREAD);

    await runtime({ state: "ready" });
    expect(chatList()).toHaveTextContent(LOADING);
    expect(chatList()).not.toHaveTextContent(UNREAD);
    expect(folderList()).toHaveTextContent(FOLDERS_LOADING);

    await chats.at(-1)!.answer([]);
    await folders.at(-1)!.answer([]);
    expect(chatList()).toHaveTextContent(NONE);
    expect(folderList()).toHaveTextContent(NO_FOLDERS);
  });

  it("says the lists could not be read when there is no runtime to ask", async () => {
    await act(async () => {
      render(
        <DesktopI18nProvider>
          <App transport={null} initialPhase="unavailable" />
        </DesktopI18nProvider>,
      );
    });

    expect(chatList()).toHaveTextContent(UNREAD);
    expect(folderList()).toHaveTextContent(FOLDERS_UNREAD);
  });
});

describe("SessionSidebar while its lists are being read (#107)", () => {
  const noop = () => undefined;

  function sidebar(props: Partial<Parameters<typeof SessionSidebar>[0]>) {
    return render(
      <DesktopI18nProvider>
        <SessionSidebar
          sessions={[]}
          workspaces={[]}
          sessionsState="loading"
          workspacesState="loading"
          onSelectSession={noop}
          onNewSession={noop}
          onToggleStar={noop}
          onDeleteSession={noop}
          onForkSession={noop}
          onBindWorkspace={noop}
          onRelinkWorkspace={noop}
          onSelectWorkspace={noop}
          {...props}
        />
      </DesktopI18nProvider>,
    );
  }

  it("needs no loading line when a conversation is already starting", () => {
    sidebar({ startingRunState: "streaming" });

    expect(chatList()).toHaveTextContent("New conversation");
    expect(chatList()).not.toHaveTextContent(LOADING);
  });

  it("needs no loading line when there are rows", () => {
    sidebar({ sessions: [chat("s1", "Fix the build")], workspaces: [folder("w1", "notes")] });

    expect(chatList()).not.toHaveTextContent(LOADING);
    expect(folderList()).not.toHaveTextContent(FOLDERS_LOADING);
  });
});
