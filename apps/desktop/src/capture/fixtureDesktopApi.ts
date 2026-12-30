// A stub preload facade for the redesign captures (issue #72): answers the renderer
// from fixture data the way `window.loopplaneDesktop` answers from the sidecar.
// Methods the captured states do not need answer an empty object.

import type { RedesignFixture } from "../../../../packages/cowork-presentation/src/__fixtures__/redesign";
import { fixtureConversationId, playRun, turnPlayer } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/player";
import * as settings from "../../../../packages/cowork-presentation/src/__fixtures__/capture/settingsData";
import type { CaptureRun } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/states";
import type { LoopPlaneDesktopApi } from "../global";

type Handler = (event: unknown) => void;

/** Any property is a callable namespace; calling one answers `{}`. */
function emptyNamespace(): unknown {
  const call = () => Promise.resolve({});
  return new Proxy(call, { get: (_target, key) => (key === "then" ? undefined : emptyNamespace()) });
}

function withFallback<T extends object>(known: T): T {
  return new Proxy(known, {
    get: (target, key) => (key in target ? (target as Record<PropertyKey, unknown>)[key] : emptyNamespace()),
  });
}

/** `loading`: the conversation and folder lists are never answered; `failed`: reading them fails (#107). */
export type UnreadLists = "loading" | "failed";

export function fixtureDesktopApi(
  fix: RedesignFixture,
  run: CaptureRun | undefined,
  unbound = false,
  unread?: UnreadLists,
): LoopPlaneDesktopApi {
  const handlers = new Map<string, Set<Handler>>();
  const sessions = fix.conversations.map((conversation, index) => ({
    session_id: fixtureConversationId(index),
    // The open conversation is the one the run is about, which may be another than the first of the list.
    title: index === 0 && run?.title ? run.title : conversation.title,
    starred: false,
  }));
  const workspaces = (unbound ? [] : fix.folders).map((folder, index) => ({
    id: `folder-${index + 1}`,
    label: folder.name,
    availability: index === fix.folders.length - 1 ? "missing" : "available",
    actions: index === fix.folders.length - 1 ? ["relink"] : [],
  }));
  const handle = { session_id: "conversation-current", subscription_id: "subscription-1" };
  const answer = <T>(value: T): Promise<T> => {
    if (unread === "loading") return new Promise<never>(() => undefined);
    if (unread === "failed") return Promise.reject(new Error("desktop.error.unavailable"));
    return Promise.resolve(value);
  };
  const push = (subscriptionId: string, message: unknown) =>
    handlers.get(subscriptionId)?.forEach((handler) => handler(message));

  /** What the run does once an approval or a question is answered. */
  const answered = (subscriptionId: string) => {
    if (run?.afterAnswer) {
      void playRun({ prompt: "", events: run.afterAnswer }, (event) =>
        push(subscriptionId, { method: "runtime.event", params: { event } }),
      );
    }
    return {};
  };

  const play = run ? turnPlayer(run) : undefined;

  const api = {
    app: withFallback({
      status: async () => ({ ready: true, initialized: true }),
      subscribeStatus: () => () => undefined,
    }),
    sessions: withFallback({
      list: () => answer({ sessions }),
      history: async () => ({ events: [] }),
      createInteractive: async () => handle,
      resumeInteractive: async () => handle,
      releaseInteractive: async () => ({ released: true }),
    }),
    projects: withFallback({ list: async () => ({ projects: [] }) }),
    workspaces: withFallback({
      list: () => answer({ workspaces }),
      probe: async () => ({ workspaces: workspaces.map((w) => ({ id: w.id, present: w.availability !== "missing" })) }),
      revalidate: async () => ({ ok: true }),
    }),
    providers: withFallback({
      get: async () => ({ provider: "anthropic", modelId: fix.current.model, hasKey: true, keyHint: "7Q2c" }),
      catalog: async () => [],
    }),
    // What the inspection section at the foot of the activity column reads: seven tools, the
    // default approval posture, this conversation's spend and nothing else the host can tell.
    inspection: withFallback({
      get: async (sessionId: string | null) => ({
        session_id: sessionId,
        skills: [],
        tools: ["read_file", "grep", "glob", "run_command", "write_file", "edit_file", "web_fetch"].map((name) => ({ name, available: true })),
        mcp: [],
        memory: [],
        unavailable: false,
      }),
    }),
    agentControls: withFallback({
      get: async () => ({
        default_mode: null,
        selectable_modes: [],
        active_run: null,
        last_accepted_run: null,
        budget: { tracking: "tracked", pricing: "priced", session_guard: "off", monthly_guard: "off" },
        actions: [],
        unavailable: false,
      }),
    }),
    capabilities: withFallback({
      list: async () => ({
        capabilities: [
          { id: "cost", label: "Cost", available: false, actions: [], status: "unavailable" },
          { id: "schedules", label: "Schedules", available: false, actions: [], status: "unavailable" },
        ],
      }),
    }),
    cost: withFallback({
      get: async () => ({ session: { status: "priced", usd: "0.042" }, monthly: { status: "unavailable", usd: null } }),
    }),
    // The settings sections: a few rows each, all editable.
    capabilityManagement: withFallback({
      mcp: withFallback({ list: async () => ({ items: settings.SETTINGS_MCP }) }),
      skills: withFallback({ list: async () => ({ items: settings.SETTINGS_SKILLS }) }),
      memory: withFallback({ list: async () => ({ items: settings.SETTINGS_MEMORY }) }),
    }),
    governance: withFallback({
      schedules: withFallback({ list: async () => ({ items: settings.SETTINGS_SCHEDULES }) }),
      contexts: withFallback({ list: async () => ({ items: settings.SETTINGS_CONTEXTS }) }),
      modelDefault: withFallback({
        get: async () => ({
          models: [{ id: fix.current.model, label: fix.current.model }],
          default: settings.SETTINGS_MODEL_DEFAULT,
        }),
      }),
    }),
    interaction: withFallback({
      subscribe: (subscriptionId: string, handler: Handler) => {
        const set = handlers.get(subscriptionId) ?? new Set<Handler>();
        set.add(handler);
        handlers.set(subscriptionId, set);
        return () => set.delete(handler);
      },
      submit: async (subscriptionId: string) => {
        if (!play) return { accepted: true };
        const end = await play((event) =>
          push(subscriptionId, { method: "runtime.event", params: { event } }),
        );
        push(subscriptionId, { method: "runtime.outcome", params: {} });
        return { accepted: true, ...end };
      },
      answerApproval: async (subscriptionId: string) => answered(subscriptionId),
      answerQuestion: async (subscriptionId: string) => answered(subscriptionId),
      revokeFileChangeGrant: async (subscriptionId: string) => ({ subscription_id: subscriptionId, file_changes_granted: false }),
    }),
  };
  return withFallback(api) as unknown as LoopPlaneDesktopApi;
}
