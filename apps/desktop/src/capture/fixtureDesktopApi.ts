// A stub preload facade for the redesign captures (issue #72): answers the renderer
// from fixture data the way `window.loopplaneDesktop` answers from the sidecar.
// Methods the captured states do not need answer an empty object.

import type { RedesignFixture } from "../../../../packages/cowork-presentation/src/__fixtures__/redesign";
import { fixtureConversationId, playRun } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/player";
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

export function fixtureDesktopApi(fix: RedesignFixture, run: CaptureRun | undefined, unbound = false): LoopPlaneDesktopApi {
  const handlers = new Map<string, Set<Handler>>();
  const sessions = fix.conversations.map((conversation, index) => ({
    session_id: fixtureConversationId(index),
    title: conversation.title,
    starred: false,
  }));
  const workspaces = (unbound ? [] : fix.folders).map((folder, index) => ({
    id: `folder-${index + 1}`,
    label: folder.name,
    availability: index === fix.folders.length - 1 ? "missing" : "available",
    actions: index === fix.folders.length - 1 ? ["relink"] : [],
  }));
  const handle = { session_id: "conversation-current", subscription_id: "subscription-1" };
  const push = (subscriptionId: string, message: unknown) =>
    handlers.get(subscriptionId)?.forEach((handler) => handler(message));

  const api = {
    app: withFallback({
      status: async () => ({ ready: true, initialized: true }),
      subscribeStatus: () => () => undefined,
    }),
    sessions: withFallback({
      list: async () => ({ sessions }),
      history: async () => ({ events: [] }),
      createInteractive: async () => handle,
      resumeInteractive: async () => handle,
      releaseInteractive: async () => ({ released: true }),
    }),
    projects: withFallback({ list: async () => ({ projects: [] }) }),
    workspaces: withFallback({
      list: async () => ({ workspaces }),
      probe: async () => ({ workspaces: workspaces.map((w) => ({ id: w.id, present: w.availability !== "missing" })) }),
      revalidate: async () => ({ ok: true }),
    }),
    providers: withFallback({
      get: async () => ({ provider: "anthropic", modelId: fix.current.model, hasKey: true, keyHint: "7Q2c" }),
      catalog: async () => [],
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
        if (!run) return { accepted: true };
        const end = await playRun(run, (event) =>
          push(subscriptionId, { method: "runtime.event", params: { event } }),
        );
        push(subscriptionId, { method: "runtime.outcome", params: {} });
        return { accepted: true, ...end };
      },
    }),
  };
  return withFallback(api) as unknown as LoopPlaneDesktopApi;
}
