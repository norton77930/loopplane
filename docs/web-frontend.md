# Web frontend

The web UI (unit 018) is a from-scratch single-page app under `apps/web/`, served as
static assets, that sits on top of the unit-011 web/API host. It lets a user chat with
the agent in the browser, watch the run stream live, answer approvals and questions,
and browse sessions — talking **only** to the public `/v1` API (REST + the SSE event
stream), never to the runtime directly. Its JavaScript toolchain is isolated from the
Python package and has its own build and test gate.

## Run it

```sh
cd apps/web
npm install
npm run dev        # Vite dev server, proxying /v1 to a running web API host
```

Point it at a running web/API host (e.g. `examples/webapi_quickstart.py`).

## The JS gate

```sh
cd apps/web
npm run typecheck  # tsc --noEmit (strict)
npm test           # vitest run
npm run build      # tsc + vite build -> static assets in apps/web/dist
```

These run in CI via `.github/workflows/web.yml`, separate from the Python gate.

## Shape

- `src/api/client.ts` — the `/v1` REST + SSE client (fetch-injectable; auth supplied at
  runtime, never baked into the bundle).
- `src/api/events.ts` — parse the SSE byte stream into normalized event objects.
- `src/state/chat.ts` — a **pure reducer** folding events into one **ordered entry list**
  (user / assistant / tool / terminated, in stream order) + pending approval/question +
  status (the unit-025 view model; was a separate conversation + timeline).
- `src/components/*` — React views (`AppShell`, `Sidebar`, `ChatHeader`, `MessageList`,
  `Markdown`, `ToolCard`, `ApprovalDialog`, `QuestionDialog`, `Composer`, `ErrorBanner`,
  `ThemeToggle`, `Login`); `src/App.tsx` wires the client + reducer to them, and
  `src/styles.css` + `src/theme/theme.ts` provide the themed look.

The deterministic core (events / reducer / client) is tested in Vitest's node env with
a stubbed `fetch` and canned event frames; the components have jsdom smoke tests. The
UI renders only metadata-safe content (assistant text; tool name + outcome; normalized
termination) and embeds no secret. It consumes the existing web API and changes nothing
server-side.

## Reading an earlier conversation, and writing on in it (ADR 0029)

Selecting a conversation in the list reads `GET /v1/sessions/{id}/messages`; that does not
open it. `chatFromMessages` (`packages/cowork-presentation/src/state/storedMessages.ts`)
turns the stored items into the same entries a live run draws, with a time on each of the
person's messages. A transcript with times shows them, gathers the tools of a run in one
line, and says which runs did not end well; the activity column then groups the tools by run,
and a "used N tools" line opens it at that run.

`open` says whether the server holds the conversation open:

- `open: false`: it is drawn as an earlier one, and nothing is opened or subscribed to. The
  composer says that a message goes on in this conversation and that the cost starts from zero;
  sending opens it (below). Its cost is not shown, because the figure would count from its last
  opening. With `stored: false` a strip with **Start a new chat** stands in the composer's place.
- `open: true` (another tab holds it): the composer stays and the event stream is followed.
  The stream can still hold frames of what was just read; `wasAlreadyRead` drops those by
  `occurred_at`. If the stream answers 404, the conversation was closed in between and is
  shown as an earlier one.
- `running` decides about a last run without an end: under way when a message can be sent,
  "not over yet" when it cannot (after a stop a run can still be ending; the page does not
  ask again), and cut off when nothing runs.
- When the stream of such a conversation ends while its last run is still open on the page, the
  records are read once more. If that fails, or the run still goes on, the connection banner with
  **Retry** shows; what waits for an answer stays. If the run is over and the conversation is
  still open, its stream is followed again. Whether a run is open is read from the transcript
  (`lastRunOpen`), not from the connection's status.
- While that last run is open and the connection is lost, the composer and **Regenerate** are
  off: the server refuses a message during a run. **Retry** is the way on.
- Items and blocks of a kind the page does not know are passed over.
- No items, `stored: false` (the server keeps no conversations) and a failed request each
  have a view of their own; a failed one can be tried again. A 404 leads to a new chat.

The old records hold no cause of a failure, no tool durations and no file names, so the page
does not show them for earlier runs. The capture views `old-read`, `old-tools`,
`old-loading`, `old-failed` and `old-empty` draw these states.

How a conversation is drawn (`stage`), whether the server holds it open (`closed`) and whether it
takes a message at all are three separate things in `App.tsx`: one that was stopped here stays as
it is and is closed, and its next message opens it again in the same way.

A message into a closed conversation shows at once under "Opening this conversation". No other
message can be sent meanwhile; Retry on the card of a failed run is held too. The page then calls
`POST /v1/sessions/{id}/open`, follows the events and submits:

- After a 200 the line says when it was opened again and which model answers, and which one did
  before when that is another. The cost and the token total are labelled as counting from then.
- After a refusal the page is as before, with the reason under the header and the message back in
  the box. **End it and send** shows only when another conversation runs (`a run is already
  active`). A 404 leads to a new chat; this is also how a server that keeps no conversations answers.
- **Stop**, a new chat or another selection while it opens gives the message back at once. An answer
  that comes later is released, and the next message waits for that.
- A 404 to a submit means that the conversation closed meanwhile: it is opened again, once for each
  message.

The capture views `reopen-ready`, `reopen-opening`, `reopen-after`, `reopen-model`,
`reopen-ending`, `reopen-busy` and `reopen-stopped` draw these states.

### Forking

**Fork** stands on the messages of every run that is over, in a conversation that is followed,
stopped or only read, but not on a message that may never have arrived. It makes a new conversation
with everything up to the end of that run, reads the list and selects the new one;
`POST /v1/sessions/{id}/fork` takes the number of a record, not a place on the screen:

- A message that was read has its number. For one sent here the page reads `/messages` and looks for
  its text (`recordedPosition` in the shared package). When it cannot tell which record it is, it
  forks nothing and says so.
- A failure shows a notice under the header and changes nothing else, also not a run under way.
- An answer that comes after the person went to another conversation, went on in this one or opened
  the settings only brings the list up to date. A failure is then not shown.

A summary with `forked_from_session_id` is a branch. It has a mark in the list, and in the header a
line that names the first conversation and leads there. "New from here" stands before the first
run that the copy did not bring: a copied record is older than the branch's `created_at`. The first
message in a branch opens it as in any earlier conversation, but the page does not call that "opened
again".

The capture views `fork-ready`, `fork-top`, `fork-after`, `fork-writing`, `fork-gone`, `fork-long`,
`fork-old`, `fork-cut`, `fork-refused` and `fork-refused-unfinished` draw these states.

## Logging in (unit 023)

Against the unit-022 per-principal backend the app must send a bearer token. `AppRoot`
(`src/AppRoot.tsx`) gates the UI: with no token it shows the **login screen**
(`src/components/Login.tsx`, a masked token field); on submit it builds an authenticated
`ApiClient` (sending `Authorization: Bearer <token>`) and shows the chat UI. The token is
held in `sessionStorage` — it survives a reload within the tab and is cleared when the tab
closes; a **Log out** control clears it, and an API **401** (an invalid or expired token)
clears it and returns to the login screen. The token is masked, never logged, never placed
in the URL, and never committed — only the user enters it. `App` is unchanged apart from an
optional `onUnauthorized` callback, so the unit-018 components and tests are untouched.

## UI overhaul (unit 025)

Unit 025 is a **frontend-only** visual + UX overhaul, mapped onto the **existing** events
and endpoints — no backend change. The app is a two-pane shell: a **sessions sidebar**
(list + recency + new chat) and a **chat column** with a sticky header (run/connection
**status** + a **Stop** control that cancels via the existing cancel endpoint + a
**light/dark theme** toggle) and a sticky **composer** (a growing textarea that disables
while a run is in flight).

Assistant messages render as **markdown** (`react-markdown` + `remark-gfm`, with raw HTML
disabled so model output cannot inject markup); each tool call renders **inline** as a
**collapsible card** that moves from running to success/failure; approvals and questions
appear as **styled in-flow dialogs** (the approval dialog adds an "always allow this
session" choice over the existing decision scope); a run end shows a **terminal marker**;
a connection failure shows a non-blocking **error banner** over the preserved
conversation; and the message list **auto-scrolls** when pinned to the bottom, with a
**jump-to-latest** affordance when the user has scrolled up.

The **theme** (light/dark) is stored in `localStorage` and defaults to the OS preference;
it is applied via a `data-theme` attribute and CSS custom properties. The api layer
(`api/*`) and the unit-023 auth gate (`AppRoot`) are **reused unchanged**; reverting the
`apps/web` presentation diff restores the unstyled-but-functional unit-018/023 app.
Reasoning display, multi-option questions, token usage, and code syntax highlighting are
**out of scope** for unit 025 (reasoning / options / usage land in unit 026; syntax
highlighting in unit 029).

## Signals (unit 026)

Unit 026 is a **frontend-only** extension that renders three signals the backend **already
emits** over the existing stream (grounded in `src/loopplane/events/envelope.py`) but the
unit-018/025 UI ignored — **no backend change**:

- **Reasoning / thinking** — `assistant-reasoning-increment` events fold into a `reasoning`
  conversation entry (merged like the answer, so it interleaves **before** the turn's answer);
  `ReasoningBlock` renders it as a distinct, de-emphasized, **collapsible** block. A turn with
  no reasoning shows nothing.
- **Question options** — the `question-asked` payload's `questions[].{ text, options }` is read
  correctly (unit 018 mis-named the field `prompt`); `QuestionDialog` renders the options as a
  select-one-or-many choice group submitting the selection as `answers`, and falls back to the
  free-text field when there are no options.
- **Token usage** — `turn-completed` carries `usage` (input / output / cached / cache write / reasoning); the
  reducer keeps `{ last, total }` and `UsageIndicator` (in the header) shows the per-turn usage
  and a session total, hidden when all-zero.

Each signal degrades gracefully when absent (the central correctness requirement); the reducer
stays a pure consumer of the existing events (Constitution VI). Reverting the `apps/web` diff
restores the unit-025 app.

## Inspection panels (unit 027)

Unit 027 adds **read-only** inspection of the agent's capabilities/context — a tabbed, right-side
`InspectionPanel` (toggled from the header) over four additive, metadata-only endpoints:
**Skills** (loaded skills + load problems), **Tools** (registered tools), **MCP** (connected
servers + their tools), and **Memory** (entries with a source + snippet, with a search box). The
panel is read-only — no execute/edit affordance — and uses the existing `ApiClient`
(`inspectSkills` / `inspectTools` / `inspectMcp` / `inspectMemory`). The backend host query methods
compose existing layers; no tool is executed and no state is mutated.

## Model selection & attachments (unit 028)

Unit 028 adds, additively in the composer: a **model selector** (`ModelSelector`, lists
`GET /v1/models` and binds the session's model — one model per run, routed in the web/API layer)
and **file attachments** (`Attachments`, upload via `POST /v1/uploads` with a per-file status).
Unit 077 replaces the former prompt-concatenation handoff with the existing structured `uploads`
request field. Images still enter through the multimodal content seam; non-image references become
bounded opaque metadata only after owner validation and only when the host projects `read_upload` as
available. The browser never reads raw upload content, and actual tool invocation remains exclusively
Gateway-routed. Files remain transient input by id; no binary durability or cross-principal sharing is added.

## Agent Controls (unit 077)

Settings now includes a first-level **Agent Controls** category backed by the owner-scoped
`GET /v1/sessions/{session_id}/agent-controls` projection. It presents host-approved one-run
permission choices (never `bypassPermissions`), authoritative non-durable active/last posture,
existing plan-exit approval state, exact session/monthly spend, enum-only budget/tracking posture,
current/bindable workspace context metadata, and safe upload/artifact references. Missing,
unpriced, partially priced, and unavailable values remain distinct; `null` is never shown as `$0`.
Permission drafts, reference attachment, and localized follow-up suggestions only update editable
client state until an explicit send. Suggestions are derived from visible state with zero network,
model, tool, or automatic-send effects. Existing deny-wins, approval ordering, Tool Gateway,
Event Bus, checkpoint, persistence, and defaults remain authoritative.

## Parity extras (unit 029)

Unit 029 is the final frontend-only polish (no backend, no ADR): **i18n** (`src/i18n/` — a `t()`
lookup over en + zh-TW string maps, an `I18nProvider` persisting the choice in `localStorage`, a
`LanguageSwitcher` in the header, with an English fallback; only UI chrome is localized);
**code syntax highlighting** (`rehype-highlight` added to the unit-025 `Markdown`, with theme-bound
`hljs` token CSS and a plain fallback for unknown languages); a **command palette** in the composer
(`CommandPalette` — typing `/` lists frontend-doable commands like toggling the inspection panel,
and `@` autocompletes skill/tool mentions from the unit-027 inspection data; backend-semantic
commands are out of scope); and a **client-side cost estimate** (`pricing.ts` — the unit-026 usage
× a bundled price table for the unit-028 selected model, shown by `UsageIndicator` as a labeled
estimate, with token counts only when no price entry exists). Each degrades gracefully.

## Shared presentation (unit 078)

Unit 078 extracted the cowork surface into `packages/cowork-presentation`, a first-party
workspace package that both Web and Desktop render from. The package owns the shell layout,
pane workspace state and the single-active interactive lease, focus and dismissal helpers,
the approval and question dialogs, and the runtime-unavailable surface. It is
presentation-only: it holds no transport, no Host reference, and no provider credential.

Each app supplies its own adapter. The Web adapter keeps talking to the unit-011 HTTP host
exactly as before, and the Desktop adapter talks to a local sidecar over stdio JSON-RPC.
Nothing about the Web app's **outward** behavior changed: the routes, the JSON envelopes,
the event stream, and the auth boundary are the same, and the Web contract suites
(`tests/contract/test_web_*_contract.py`, `test_webapi_boundary.py`,
`test_web_type_artifacts.py`) assert that from the committed tree.

Workspace resolution runs off a **single root lock**. Install from the repository root with
`npm ci` and address a workspace explicitly, for example `npm test -w @loopplane/web`; there
is no per-app lock any more.
