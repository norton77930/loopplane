// A scripted web API for the redesign captures (issue #72): the `fetch` behind the
// real ApiClient answers from fixture data instead of a host. Routes the captured
// states do not need answer 404, which the app already handles.

import { ADVANCE } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/clock";
import { CURRENT_CONVERSATION, fixtureConversationId, fixtureTime, playRun, turnPlayer } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/player";
import * as settings from "../../../../packages/cowork-presentation/src/__fixtures__/capture/settingsData";
import type { CaptureRun, CaptureState } from "../../../../packages/cowork-presentation/src/__fixtures__/capture/states";
import { BRANCH_REPLY, NEXT_MESSAGE, oldConversation } from "../../../../packages/cowork-presentation/src/__fixtures__/oldConversation";
import type { FixtureLocale, RedesignFixture } from "../../../../packages/cowork-presentation/src/__fixtures__/redesign";
import type { RawEvent, SessionSummary } from "../api/types";

const CURRENT = CURRENT_CONVERSATION;

/** Where the earlier conversation stands in the fixture's list. */
export const OLD_INDEX = 5;
const OLD = fixtureConversationId(OLD_INDEX);
const BRANCH = "conversation-branch";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** What the host answers when the earlier conversation is read. */
function oldMessages(old: CaptureState["old"], lang: FixtureLocale): Response | Promise<Response> {
  if (old === "loading") return new Promise(() => undefined);
  if (old === "failed") return json({ detail: "failed" }, 500);
  if (old === "refused") return json(refused(lang));
  if (old === "messages") return json(oldConversation(lang, new Date(fixtureTime("earlier", OLD_INDEX))));
  return json({ open: false, running: false, stored: true, items: [] });
}

/** The records of the earlier conversation whose last run was cut off in its answer. */
function cutOff(lang: FixtureLocale) {
  const whole = oldConversation(lang, new Date(fixtureTime("earlier", OLD_INDEX)));
  const items = whole.items.slice(0, -1);
  const last = items[items.length - 1]!;
  if ("blocks" in last && last.blocks[0]?.kind === "text") last.blocks[0].text = last.blocks[0].text.split("\n\n")[0]!;
  return { ...whole, items };
}

/** The earlier conversation with one more message, which the provider refused. */
function refused(lang: FixtureLocale) {
  const whole = oldConversation(lang, new Date(fixtureTime("earlier", OLD_INDEX)));
  const last = whole.items[whole.items.length - 1]!;
  const asked = { position: last.position + 1, recorded_at: last.recorded_at, role: "user" as const, blocks: [{ kind: "text" as const, text: NEXT_MESSAGE[lang] }] };
  return { ...whole, items: [...whole.items, asked, { position: last.position + 2, recorded_at: last.recorded_at, ended: "unrecoverable-error", turns_taken: 0 }] };
}

/** Its branch: the first run. */
function branchMessages(lang: FixtureLocale) {
  const whole = oldConversation(lang, new Date(fixtureTime("earlier", OLD_INDEX)));
  return { ...whole, items: whole.items.slice(0, whole.items.findIndex((item) => "ended" in item) + 1) };
}

export function fixtureFetch(
  fix: RedesignFixture,
  run: CaptureRun | undefined,
  { old, reopen, fork, lang = "en" }: Pick<CaptureState, "old" | "reopen" | "fork"> & { lang?: FixtureLocale } = {},
): typeof fetch {
  let sessions: SessionSummary[] = fix.conversations.map((conversation, index) => ({
    session_id: fixtureConversationId(index),
    label: index === 0 && run?.title ? run.title : conversation.title,
    created_at: fixtureTime(conversation.group, index),
    last_active_at: fixtureTime(conversation.group, index),
    model: fix.current.model,
    starred: false,
  }));
  const encoder = new TextEncoder();
  let stream: ReadableStreamDefaultController<Uint8Array> | null = null;
  const queued: RawEvent[] = [];
  const emit = (event: RawEvent) => {
    if (!stream) {
      queued.push(event);
      return;
    }
    stream.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`));
  };

  const play = run ? turnPlayer(run) : undefined;

  return async (input, init) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, location.href);
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.pathname;
    if (path === "/v1/sessions" && method === "GET") return json(sessions);
    if (path === "/v1/sessions" && method === "POST") return json({ session_id: CURRENT });
    if (path === "/v1/models") return json([{ id: fix.current.model, label: fix.current.model }]);
    if (path === `/v1/sessions/${OLD}/open`) {
      if (!reopen || reopen.answer === "never") return new Promise(() => undefined);
      if (reopen.answer !== "opened") return json({ detail: reopen.answer }, 409);
      return json({ session_id: OLD, model: reopen.model ?? fix.current.model });
    }
    if (reopen?.answer === "opened") {
      if (path === `/v1/sessions/${OLD}/submit`) return json(await playRun({ prompt: "", events: reopen.events(lang) }, emit));
      if (path === `/v1/sessions/${OLD}/cost`) return json({ session_id: OLD, usd_spent: reopen.cost });
      if (path === `/v1/sessions/${OLD}/cancel`) return json({ resolved: true });
    }
    if ([CURRENT, OLD, BRANCH].some((id) => path === `/v1/sessions/${id}/events`)) {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          stream = controller;
          queued.splice(0).forEach(emit);
        },
      });
      return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
    }
    if (path === `/v1/sessions/${CURRENT}/submit`) {
      if (!play) return json({ accepted: true });
      return json({ accepted: true, ...(await play(emit)) });
    }
    if (path === `/v1/sessions/${OLD}/fork`) {
      if (!fork || fork.refused) return json({ detail: fork?.refused }, 400);
      const now = new Date().toISOString();
      const branch = { ...sessions[OLD_INDEX]!, session_id: BRANCH, created_at: now, last_active_at: now, forked_from_session_id: OLD };
      sessions = [branch, ...sessions.filter((each) => !fork.originDeleted || each.session_id !== OLD)];
      return json({ session_id: BRANCH });
    }
    if (path === `/v1/sessions/${BRANCH}/messages`) return json(branchMessages(lang));
    if (path === `/v1/sessions/${BRANCH}/open`) return json({ session_id: BRANCH, model: fix.current.model });
    if (path === `/v1/sessions/${BRANCH}/cost`) return json({ session_id: BRANCH, usd_spent: "0.004" });
    if (path === `/v1/sessions/${BRANCH}/submit`) {
      const reply = BRANCH_REPLY[lang];
      const events = (value: string): RawEvent[] => [
        { type: ADVANCE, payload: { ms: 4_000 } },
        { type: "assistant-output-increment", payload: { text: value } },
      ];
      return json(
        await playRun(
          fork?.replying
            ? { prompt: "", events: events(reply.slice(0, reply.lastIndexOf("\n- "))) }
            : { prompt: "", events: events(reply), end: { reason: "natural-completion", turns: 1 } },
          emit,
        ),
      );
    }
    if (path === `/v1/sessions/${OLD}/messages` && fork?.cutOff) return json(cutOff(lang));
    if (path === `/v1/sessions/${OLD}/messages`) return oldMessages(old, lang);
    if (path.endsWith("/messages")) return json({ open: false, running: false, stored: true, items: [] });
    // An approval or question answered from the capture route (the keyboard script drives it).
    if (method === "POST" && /\/v1\/sessions\/[^/]+\/(approvals|questions)\//.test(path)) {
      if (run?.afterAnswer) void playRun({ prompt: "", events: run.afterAnswer }, emit);
      return json({});
    }
    // The settings sections: a few rows each, all editable.
    if (path === `/v1/sessions/${CURRENT}/cost`) return json({ session_id: CURRENT, usd_spent: "0.042" });
    if (path === "/v1/capabilities/settings") return json(settings.SETTINGS_STATUS);
    if (path === "/v1/capabilities/memory") return json(settings.SETTINGS_MEMORY);
    if (path === "/v1/capabilities/skills") return json(settings.SETTINGS_SKILLS);
    if (path === "/v1/capabilities/mcp") return json(settings.SETTINGS_MCP);
    if (path === "/v1/capabilities/contexts") return json(settings.SETTINGS_CONTEXTS);
    if (path === "/v1/capabilities/schedules") return json(settings.SETTINGS_SCHEDULES);
    if (path === "/v1/capabilities/model-default") return json(settings.SETTINGS_MODEL_DEFAULT);
    // The inspection panel: the fixture lists none, so it shows its own empty state.
    if (path === "/v1/inspect/skills") return json({ skills: [], problems: [] });
    if (path.startsWith("/v1/inspect/")) return json([]);
    return json({ detail: "not in the capture fixture" }, 404);
  };
}
