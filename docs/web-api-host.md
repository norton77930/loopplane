# Web / API Host (`loopplane.webapi`)

Expose the public **Host Application Interface** ([`loopplane.host`](./embedding-host.md)) over a
network API: start a run, stream its normalized events, drive an interactive session, inspect
sessions/history/artifacts, and guard all of it behind an authentication boundary.

It is an **additive transport**. It embeds a `LoopPlaneHost`; it drives no runtime internals, executes
no tool itself (Constitution V), and consumes the normalized event stream as a host consumer — it
never re-emits the live bus (Constitution VI). It requires the `web` extra
(`pip install loopplane[web]`).

## Mount it

```python
from loopplane.webapi import create_app

app = create_app(host, authenticator=my_verifier, api_prefix="/v1")
```

`create_app(host, *, authenticator=None, api_prefix="/v1") -> FastAPI` returns an ASGI app. Serve it
with any ASGI server, or drive it in-process with a test client (no socket). See
[`examples/webapi_quickstart.py`](../examples/webapi_quickstart.py).

Optional `admission=` (unit 085, default `None`) is a cluster-scoped principal grant used when more
than one worker serves the same deployment. Omit it for today's in-process 061/072 behaviour. When
set, a second overlapping run for the same principal is **409** `a run is already active`; an
outstanding-work overage is **429** `capacity exceeded` (the outstanding number comes from the
host's 072 fairness object, not a second knob on the coordinator). Multi-worker production uses
`PostgresAdmissionStore` (`loopplane[postgres]`); tests share one `InMemoryAdmissionStore` across
simulated workers. Sticky load-balancing is not the enforcement.

## The surface

All paths omit the configurable `api_prefix` (default `/v1`). Every route is behind the auth boundary.

| Method & path | Does |
|---|---|
| `POST /runs` | Start one run; returns a metadata-only `RunResult` (terminal reason, turns, history view, consumer failures). A sequential-run conflict → `409`. |
| `POST /runs/events` | Start one run and stream its normalized events as **SSE** in recorded order, then an `outcome` frame. |
| `POST /sessions` | Open an interactive session → `{session_id}`. `409` / `429` only when something is busy; any other failure while it opens is a `500` and touches no other session. |
| `GET /sessions/{id}/events` | The session's live **SSE** event stream. |
| `POST /sessions/{id}/submit` | Drive the session to its outcome (a pending approval/question is answered out-of-band). A second submit while a run works → `409`; after a stop or a delete → `404`. |
| `POST /sessions/{id}/live-ticket` | A one-time ticket for the live channel. |
| `WS /sessions/{id}/live?ticket=…` | The live channel: submits, answers and `abort` over one connection, and the events of the session when `sse_replay_buffer` is above 0. A refused message gets an `error` frame with a `detail`, for example `a run is already active`; once the session was stopped or deleted it is `not found`, and nothing runs. |
| `POST /sessions/{id}/approvals/{request_id}` | Answer a pending approval → `{resolved}`. |
| `POST /sessions/{id}/questions/{request_id}` | Answer a pending question → `{resolved}`. |
| `POST /sessions/{id}/cancel` | Cancel + close the session (never hangs). |
| `GET /sessions` | List known sessions (public-safe summaries). |
| `GET /sessions/{id}/history` | A metadata-only history snapshot. |
| `GET /sessions/{id}/messages` | What was said, read from the stored records, for the owner only (ADR 0029). |
| `POST /sessions/{id}/open` | Open an old conversation again, so that it takes messages → `{session_id, model}`. One that is open stays as it is (`200`). `409` / `429` as for `POST /sessions`, `404` for anybody but its owner. See below. |
| `POST /sessions/{id}/fork` | Copy an own conversation up to a place in it into a new one → `{session_id}` of the new one. `400` when it cannot be forked there, `404` for anybody but its owner. See below. |
| `POST /sessions/{id}/resume` | Resume a session from durable records. A session that is open in this process stays as it is (`200`). |
| `GET /sessions/{id}/artifacts/{ref}` | Retrieve an offloaded artifact, or `404`. |

See [contracts/web-api.md](../specs/011-loopplane-web-api-host/contracts/web-api.md) for the full
request/response shapes and status codes.

### Opening an old conversation again

`POST /sessions/{id}/open` works after a stop and after a restart, and also at once after a stop: it
waits up to five seconds for the run that was stopped.

- **Kept:** the id, everything said so far, and the event numbers, which go on rising, so a client
  can read on with its last one.
- **Starts anew:** the cost and token counts of the conversation and its per-conversation limit, the
  answers "allow for this conversation", and the `session_start` hook, which fires with the first
  message.
- **Model:** the one the conversation had. When that is no longer offered, or the records name none,
  it is the one a new conversation would get. `model` in the answer is the catalog name in use, `null`
  for the server's own. The session list keeps showing the model the conversation began with.
- **Two different `409`:** `a run is already active` means that something else holds the place;
  `the conversation is still ending` means "not ready yet, try again": its last run has not ended, or
  another request is opening or changing it.
- A host that stores no records has no old conversations and answers `404`.
- A message that was stopped before any answer is still shown, but the model does not get it.

**Several web workers over one store.** Two workers that have the same conversation open both write its
records: the file store then repeats record numbers, and SQLite answers one message with `500`.

- Use `admission=` with a shared store, and keep the limit of one opening per person. That is the
  default; with a pool it is `per_principal_in_flight=1`.
- **Send all requests of one person to the same worker.** `admission=` alone leaves two gaps:
  - Right after a stop only the worker that ran the stopped run waits for its end. When another worker
    opens the conversation at once, both can still write.
  - It does not look at a rename, a star or a context. Another worker can write one while the
    conversation is open in the first.

### Forking a conversation

`POST /sessions/{id}/fork` with `{"sequence": <number>}` makes a new conversation that holds the
earlier messages. The first one is not changed, and each can be deleted without the other. The fork
is not open: `POST /sessions/{id}/open` opens it like any old conversation.

- **Where:** `sequence` is a `position` from `GET /sessions/{id}/messages`. The whole run that holds
  this message or run end is copied, and everything before it. `0` means every finished run. `title`
  and `model` are optional; without them the fork takes those of the first conversation.
- **Copied:** the messages, the tool calls with their results, how the runs ended, and the stored
  results (artifacts), under the same references. An uploaded file stays readable while the upload
  store keeps it.
- **Not copied:** the cost and token counts, and the turn audit. Both begin anew in the fork.
- **Two different `400`:** `the conversation cannot be forked there` means that the number belongs to
  no record or to a run that has not ended; `this server cannot fork conversations` means that the
  host stores no records, or that its own store cannot write a whole conversation at once.
- A refusal writes nothing. After an error (`500`) the server erases the fork again, in one attempt.
  When that fails too, a fork without all its stored results stays in the list and can be deleted.

## The event stream (Constitution VI)

The SSE stream forwards each normalized event verbatim as `data: <serialize_event(event)>\n\n`, in the
events' **recorded order** (monotonic `sequence`, never wall-clock). The host is a *consumer* of the
recorded stream — it adds nothing and re-emits nothing. The run is driven on an unbounded channel so a
slow, failing, or disconnecting client can never crash or hang it; an unread/closed stream is dropped
and the run still terminates.

## Metadata-only responses vs. the stream

A sharp line:

- **JSON response bodies** (run result, history, session summaries, errors) are **metadata-only**:
  ids, counts, public-safe reasons. History is projected to `{role, block_count}` — never the raw
  `ContentBlock` text or tool I/O.
- **Some answers do carry content, to the owner only:** artifacts, the snippets of the session search,
  and `GET /v1/sessions/{id}/messages` (ADR 0029 D1). Everybody else gets `404` or an empty result.
- **`GET /v1/sessions/{id}/messages`** opens and admits nothing, so it also answers after a restart
  and while the run slot is taken. The answer is `{open, running, stored, items}`. `open`: a message
  can be sent. `running`: a run of the conversation is under way in this server process (also one
  that was stopped and has not ended yet), so a last run without an end is not cut off. `stored` is
  `false` on a host that keeps no records. Each item has its record number (`position`) and time,
  and either a `role` with blocks or how a run `ended`. A picture or document is named without its
  bytes, an uploaded file that is not an image shows as `attached-file`, and provider signatures are
  left out. With a host pool whose hosts have a store each, a conversation that has ended is not
  found. Clients must ignore items and block kinds they do not know.
- **Inspection endpoints** (`GET /v1/inspect/{skills,tools,mcp,memory}`, unit 027) are
  **read-only and metadata-only**: loaded skills (+ load problems), registered tools, connected
  MCP servers (+ their tools, derived from the `external-server:` descriptor source — never the
  MCP config's args/url), and memory entries (source + bounded snippet). They are auth-gated,
  execute no tool, and mutate nothing.
- **Model catalog + uploads** (unit 028): `GET /v1/models` lists the operator's pre-configured
  single-model hosts (metadata-only — ids/labels, never api keys); a run carries an optional
  `model` id routed to the chosen host (one model per run, shared checkpoint). `POST /v1/uploads`
  (auth-gated, per-principal, size-limited; an oversize body is a `413` with
  `{"detail": "upload too large", "max_bytes": <limit>}`) stores a file and returns an unguessable reference;
  the agent reads it on demand via the `read_upload` gateway tool — transient input, never
  embedded into the content model.
- **The event stream** carries the run's own normalized content (assistant output, etc.) to the
  authenticated client, because that is what a streaming consumer needs (Constitution VI). That is the
  client receiving the run's output by design — not a committed-artifact leak (Principle VII governs
  what ships in the repo, which uses only public-safe fixtures).

## The authentication boundary

Authentication is a **pluggable, default-deny** boundary: an embedder-injected verifier
`Authenticator = (credential: str | None) -> Awaitable[Principal | None]`, read from the request's
`Authorization` header and enforced before any route reaches the host. The verifier maps the credential to
a `Principal` identity (which admits and scopes session ownership, 022), or returns `None` to deny; a
missing or **raising** verdict also denies, with a fixed `401 {"detail": "unauthorized"}` that never echoes
the credential. A reference `token_authenticator` (maps `Bearer <token>` → `Principal`) ships for dev/tests. With **no** authenticator
injected the default denies every request, so an unconfigured host is safe. The host ships no credential
store, token issuer, or login flow — that is out of scope (a reserved extension point).

## Boundary

`loopplane.webapi` imports only `loopplane.host` and `loopplane.events` (plus the FastAPI/Starlette
transport and stdlib). It never imports the controller, gateway, dispatcher, or a sibling layer; it
executes no tool and re-emits no live bus. An import-boundary audit enforces it
([contracts/web-boundary.md](../specs/011-loopplane-web-api-host/contracts/web-boundary.md)).

## Reserved extension points (named, not built)

A web UI / dashboard (unit 012); real cloud deployment, TLS termination, and worker scaling; multi-tenant
user management, a persistent credential/identity store, and OAuth / SSO; rate limiting and quotas beyond
the auth boundary (governance is unit 009); bidirectional realtime collaboration and distributed session
sharing.

## Desktop parity (unit 078)

Unit 078 gave the Desktop app the same cowork surface through the shared
`packages/cowork-presentation` package, and it changed **nothing** here. The Desktop app
does not mount, call, or depend on this host: it spawns a local Python sidecar and speaks
JSON-RPC V1 over stdio, opening no port. Every route, JSON envelope, event-stream frame,
and authentication rule on this surface is unchanged, and the Web contract suites plus
`tests/contract/test_webapi_boundary.py` assert that from the committed tree.
