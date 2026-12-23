/**
 * Settings > Capabilities (#59): the list belongs to the runtime, not to a
 * conversation, so it is there with none open; a request still on its way is
 * told apart from one that failed, and the last list stays while one runs.
 */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import type { RawEvent } from "@web/api/types";

import { App } from "../App";
import { DesktopI18nProvider } from "../i18n";
import type { SidecarTransport } from "../sidecar";

type Reply = { capabilities: Array<Record<string, unknown>> };

const LOADING = "Loading capability status…";
const UNAVAILABLE = "Capability status unavailable.";

const available = (id: string): Reply => ({
  capabilities: [{ id, label: id, available: true, actions: [], status: "available" }],
});

/** Requests for the list, each answered by the test. */
function requests() {
  const asked: Array<{ answer: (reply: Reply) => Promise<void>; fail: () => Promise<void> }> = [];
  const list = vi.fn(
    () =>
      new Promise<Reply>((resolve, reject) => {
        asked.push({
          answer: (reply) => act(async () => resolve(reply)),
          fail: () => act(async () => reject(new Error("desktop.error.unavailable"))),
        });
      }),
  );
  return { list, asked };
}

function installApi(list: () => Promise<Reply>, overrides: Record<string, unknown> = {}) {
  const handle: { emit: (event: unknown) => void } = { emit: () => undefined };
  (window as unknown as { loopplaneDesktop: unknown }).loopplaneDesktop = {
    app: {
      subscribeStatus: (next: (event: unknown) => void) => {
        handle.emit = next;
        return () => undefined;
      },
    },
    capabilities: { list, invokeAction: vi.fn() },
    inspection: { get: async () => ({}) },
    agentControls: { get: async () => ({}) },
    ...overrides,
  };
  return (params: Record<string, unknown>) =>
    act(async () => handle.emit({ method: "runtime.state", params }));
}

function transportWith(overrides: Record<string, unknown> = {}): SidecarTransport {
  return {
    run: async function* () {},
    cancel: () => undefined,
    status: async () => ({ ready: true }),
    dispose: async () => undefined,
    listSessions: async () => [],
    listWorkspaces: async () => [],
    setDraft: () => undefined,
    clearDraft: () => undefined,
    resetConnection: () => undefined,
    activeSessionId: null,
    activeSubscriptionId: null,
    ...overrides,
  } as unknown as SidecarTransport;
}

async function mount(transport = transportWith(), resume: string | null = null) {
  await act(async () => {
    render(
      <DesktopI18nProvider>
        <App transport={transport} resumeSessionId={resume} />
      </DesktopI18nProvider>,
    );
  });
}

function openCapabilities() {
  fireEvent.click(screen.getByRole("button", { name: /^(Settings|設定)$/ }));
  fireEvent.click(screen.getByRole("tab", { name: /^(Capabilities|功能)$/ }));
}

afterEach(() => {
  localStorage.clear();
  delete (window as unknown as { loopplaneDesktop?: unknown }).loopplaneDesktop;
});

describe("the capability list in Settings (#59)", () => {
  it("lists the capabilities with no conversation open, and says it is loading until then", async () => {
    const { list, asked } = requests();
    installApi(list);
    await mount();
    openCapabilities();

    expect(screen.getByText(LOADING)).toBeInTheDocument();
    expect(screen.queryByText(UNAVAILABLE)).toBeNull();

    await asked.at(-1)!.answer(available("memory"));

    expect(screen.getByLabelText("Capability status")).toHaveTextContent("Memory");
    expect(screen.queryByText(LOADING)).toBeNull();
  });

  it("says in Traditional Chinese that it is loading", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    installApi(requests().list);
    await mount();
    openCapabilities();

    expect(screen.getByText("正在載入功能狀態…")).toBeInTheDocument();
  });

  it.each([
    ["en", "Capability status", "Unavailable"],
    ["zh-TW", "功能狀態", "無法使用"],
  ])("says of the item, not of the runtime, that it is unavailable (%s)", async (locale, list, word) => {
    localStorage.setItem("loopplane-locale", locale);
    installApi(async () => ({
      capabilities: [{ id: "cost", label: "cost", available: false, actions: [], status: "unavailable" }],
    }));
    await mount();
    openCapabilities();

    const item = within(await screen.findByLabelText(list)).getByRole("definition");
    expect(item.textContent).toBe(word);
  });

  it("says unavailable once the request has failed", async () => {
    const { list, asked } = requests();
    installApi(list);
    await mount();
    openCapabilities();
    for (const request of asked) await request.fail();

    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByText(LOADING)).toBeNull();
  });

  it("keeps the list while a request sent during a run waits for the run to end", async () => {
    const { list, asked } = requests();
    installApi(list);
    let finish!: () => void;
    const running = new Promise<void>((resolve) => {
      finish = resolve;
    });
    await mount(
      transportWith({
        activeSessionId: "s-1",
        run: async function* () {
          yield { type: "assistant-output-increment", payload: { text: "partial", turn_index: 0 } } as RawEvent;
          await running;
          yield { type: "run-terminated", payload: { reason: "natural-completion", turns_taken: 1 } } as RawEvent;
        },
      }),
    );
    await asked.at(-1)!.answer(available("memory"));
    const before = asked.length;

    fireEvent.change(screen.getByLabelText("LoopPlane smoke prompt"), { target: { value: "go" } });
    fireEvent.click(screen.getByRole("button", { name: "LoopPlane smoke submit" }));
    await screen.findByText("partial");
    await waitFor(() => expect(asked.length).toBeGreaterThan(before));
    openCapabilities();

    expect(screen.getByLabelText("Capability status")).toHaveTextContent("Memory");
    await act(async () => finish());
    await asked.at(-1)!.answer(available("skills"));
    expect(screen.getByLabelText("Capability status")).toHaveTextContent("Skills");
  });

  it.each(["inspection", "agentControls"])("keeps the list when %s cannot be read", async (failing) => {
    installApi(async () => available("memory"), {
      [failing]: { get: async () => Promise.reject(new Error("desktop.error.unavailable")) },
    });
    await mount(transportWith(), "s-1");
    openCapabilities();

    expect(await screen.findByLabelText("Capability status")).toHaveTextContent("Memory");
  });

  it("drops the list of a runtime that stopped, and asks the one that replaces it", async () => {
    const { list, asked } = requests();
    const emit = installApi(list);
    await mount();
    await asked.at(-1)!.answer(available("memory"));
    // Asked of the old runtime and still unanswered when it stops.
    await emit({ state: "ready" });
    const old = asked.at(-1)!;
    openCapabilities();

    await emit({ state: "failed", recovery: "restart_runtime" });
    expect(screen.queryByLabelText("Capability status")).toBeNull();
    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument();

    const before = asked.length;
    await emit({ state: "ready" });
    expect(asked.length).toBeGreaterThan(before);
    await old.answer(available("memory"));
    expect(screen.getByText(LOADING)).toBeInTheDocument();
    await asked.at(-1)!.answer(available("skills"));
    expect(screen.getByLabelText("Capability status")).toHaveTextContent("Skills");
  });
});
