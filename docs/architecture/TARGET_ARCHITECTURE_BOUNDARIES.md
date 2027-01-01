# LoopPlane Target Architecture Boundaries (Normative)

> Operationalizes Principles IV–VI of `.specify/memory/constitution.md` per package; on conflict, the constitution wins.
> **MUST / MUST NOT / SHOULD** are normative. An AI agent MUST stop and obtain human approval before violating any MUST(-NOT).
> Import directions between packages are enforced by the contract suite (`tests/contract/test_import_matrix.py` and the `test_*_boundary.py` guards); this document keeps what those guards cannot check.

## 0. Global invariants (referenced as G# below)

- **G1 — The Gateway is the single tool-execution point** (Constitution V). Every tool concern (registry, resolve, permission, execution, timeout, error normalization, size management) MUST sit behind `ToolGateway`, whose stages run in order: resolve → validate → before-tool hook (validate again if it changed the input) → decide → for an ask: approval model, if the ask and the run allow one (its yes goes straight to execute) → reviewer check → tool precheck → approval → execute → normalize → size-manage (ADR 0024, ADR 0032).
- **G2 — Single event-bus owner** (Constitution VI). `EventSink` (`events/emitter.py`) is the runtime's only outbound seam; consumers (webapi/studio/cli/inspect) MUST NOT re-emit the live bus. `SCHEMA_VERSION` changes are versioned contract changes and MUST pass a human approval gate.
- **G3 — Persistence**. Checkpointing is append-only and `controller` owns its recording boundary; no other package may write session state on its own.
- **G4 — Optional dependencies**. Beyond the base deps, a third-party import uses one of four patterns: ① lazy import inside a function; ② injected client + TYPE_CHECKING; ③ package-level extra (`webapi` only); ④ env gate + try/except ImportError (`observability` only). `tests/contract/test_structure_guards.py` enforces this; new extras MUST still be maintainer-approved.
- **G5 — Default-off / byte-identity**. A new knob left unset MUST leave behavior byte-identical. Changing any default MUST pass a human approval gate (the `RuntimeConfig` defaults are pinned by `tests/contract/test_structure_guards.py`).
- **G6 — Layering**. Phase-1 runtime ← Phase-2 host ← Phase-3 engineering; higher layers use only lower layers' public surfaces. `engineering.run_loop` is the only launch entry for Phase-3 features (scheduling/orchestration/review/recall).
- **G7 — Testing**. Behavior changes MUST ship with tests (Constitution X); convention = `unit/test_<pkg>_core` + `contract/test_<pkg>_boundary` + `integration/test_<pkg>_us*`.
- **G8 — Docs**. Public API changes update `docs/api-reference.md` in the same unit; significant capabilities SHOULD have an example (currently behind).

## 1. core runtime (`loop`, `model`, `gateway`, `events`, `context.py`, `errors.py`, `hooks`, `approval`, `budget`, `artifacts`, `checkpoint`, `memory`, `controller`, `fairness.py`, `long_paths.py`, `schema_check.py`, `line_patterns.py`)

- **Responsibility**: turn cycle, model boundary, the single tool chokepoint, normalized events, session records and lifecycle. `AgentLoop` never persists, never formats, never authorizes. The approval model lives in the same package (`loop/approval_judge.py`), but it only answers when the Gateway asks: the Gateway still decides whether a call runs.
- **Schemas from outside**: only `schema_check.py` uses `jsonschema`. A tool's input, a structured answer and a supplied `output_schema` all go through it, because it limits the time of a check and where a `$ref` may lead.
- **Patterns from outside**: a pattern from a model or a schema runs through `line_patterns.py`, never through Python's `re`, whose time can explode. It writes the pattern for the engine of Pydantic and refuses what it does not know; `schema_check.py` uses the same engine; each of the two has its own work limit.
- **Internal-only**: gateway stage implementations, `checkpoint/records.py` serde details, the sequencer, `BatchingSink` internals.
- **Event-stream rules**: only loop/controller emit events, via `EventEmitter` (G2).
- **Tool-gateway rules**: approval/budget/fairness participate only as decide-stage or in-loop policies. A policy that needs a person SHOULD return `PolicyAsk`; `loopplane.approval` owns the one round-trip and the gateway only places it last, on the input that will run. Only the gateway calls an adapter's optional `precheck` (a wrapping adapter passes it through behind its own checks), which MUST change nothing, and `invoke` MUST keep every check its precheck makes (ADR 0024). An ask with `model_may_answer=True` goes to `RunContext.approval_judge` first (`loop/approval_judge.py`, built per run by the controller); it MUST NOT deny, and every failure of it goes to the person (ADR 0032).
- **Testing**: event/checkpoint schema changes MUST update contract tests in the same change.
- **AI cautions**: `SCHEMA_VERSION` / `RECORD_SCHEMA_VERSION` changes need a human gate first; changing a `context.py` Protocol signature breaks tools, assembly and controller at once.

## 2. host (`host`, `cli`, `commands`)

- **Responsibility**: the embedding seam (`LoopPlaneHost`/`RuntimeConfig`), the single composition root `assemble`, the CLI host (console script `loopplane`), and slash commands.
- **Forbidden**: `commands` MUST NOT become a tool and MUST NOT bypass the Gateway or the event bus.
- **Internal-only**: assembly wiring internals, `_resolve_permission_mode`.
- **Event-stream rules**: consume, never re-emit (G2). An event and the outcome fields go to the run that emitted them, never to whichever session is bound now (ADR 0025).
- **Docs**: keep `docs/embedding-host.md` and `docs/cli.md` in sync.
- **AI cautions**: the lazy imports in `assembly.py` are deliberate (optional extras and the engineering → host → assembly import cycle); do not "tidy" them.

## 3. webapi

- **Responsibility**: ASGI transport (HTTP/SSE/WS) over `LoopPlaneHost`; token and JWT+JWKS auth; `EventReplayStore`; `TenantHostPool`; optional cross-process admission leases (ADR 0020: ephemeral serving grants, **not** session state); cost and capability-management endpoints.
- **Forbidden**: MUST NOT re-compose runtime internals, execute tools, or re-emit the live bus.
- **Outward contract**: `apps/web` and `apps/desktop` consume it through backend-owned generated types; `loopplane.cli`'s remote bridge is a **third consumer**, hand-written, reading routes, JSON keys and the SSE frame grammar directly (ADR 0018). Its integration tests run against a real `create_app`, so same-tree drift breaks them, but cross-release skew is not covered: a contract change must consider the CLI as well as the two apps, and is a human gate.
- **Internal-only**: streaming implementation, pool internals, JWKS resolver details.
- **Event-stream rules**: SSE/WS are pure transport; replay persistence belongs to the web boundary, not the `events` package.
- **Persistence rules**: replay-store backends and optional admission-grant tables (leases, not checkpoints); session state still flows through the controller (G3).
- **Docs**: `docs/web-api-host.md`; contract changes regenerate the shared types.
- **AI cautions**: `webapi/auth_jwt.py` (JWKS refresh throttle / negative-kid cache / single-flight, default-ON) is security-sensitive and easy to weaken subtly; `webapi/app.py` is the route-aggregation hotspot, so check pool/principal boundaries before adding routes.

## 4. studio

- **Responsibility**: local desktop/studio dev host + `InProcessSidecar`.
- **AI cautions**: `apps/desktop` depends on the sidecar interface; changes require checking the desktop app in the same pass.

## 5. engineering (with `scheduling`, `packs`, `review`, `recall`, `orchestration`)

- **Responsibility**: the Phase-3 outer control loop (`run_loop`, `LoopDefinition`); trigger scheduling, validator/evaluator packs, human review flows, recall assembly, multi-agent composition.
- **Event-stream rules**: owns its own loop/scheduler events; MUST NOT touch runtime-bus ownership (G2).
- **Testing**: `engineering` has thin coverage for its size; SHOULD add tests before changing it.
- **AI cautions**: a "shortcut" that drives `AgentLoop` directly instead of `run_loop` violates G6.

## 6. governance

- **Responsibility**: pure decide-stage policy deciders (permission / path / capability / budget / network / plan mode / sandbox profile / rule DSL / `modes.py` `PERMISSION_MODES`).
- **AI cautions**: a new policy MUST return `PolicyVerdict` (`PolicyAsk` to involve a person), MUST be composable (combinators), MUST be off by default (G5), and MUST NOT execute, resolve or OS-sandbox a tool. Only the default of `permission_mode="auto"` may set `model_may_answer` (ADR 0032 D2; guarded by `tests/contract/test_structure_guards.py`).

## 7. tools

- **Responsibility**: built-in tool implementations of the gateway SPI, the supervisors (background/scheduling/messaging/worktree, implementing the `context.py` Protocols), and command executors (`LocalJailCommandExecutor`, `DockerCommandExecutor`).
- **AI cautions**: `allowed_tools` drops a multi-tool adapter as a whole. The tools → `orchestration` edge exists only for the dynamic-subagent path sanctioned by `specs/043-dynamic-subagents/contracts/spawn-subagent.md`; MUST NOT widen it, and MUST NOT "fix" it by removing the import unless that spec is superseded. The `events.envelope` / `memory.store` edges grant no ownership: tools MUST NOT own the event bus, write checkpoint or session state, or bypass gateway-managed persistence (G2/G3).

## 8. adapters

- **Responsibility**: external model/tool-source integration (anthropic/gemini/openai/openai_compat/mcp).
- **AI cautions**: keep cross-adapter alignment points in step: `provider_signature`, `cache_control`, `DocumentBlock` mapping, the `TurnEnd.finish` mapping, and `classify_error` (`adapters/_model_errors.py`). Errors MUST be normalized to a public-safe form.

## 9. toolkit

- **Responsibility**: offline tool-ecosystem organization **above** the Gateway (discover/catalog/manifest/version).
- **AI cautions**: any proposal that "also lets the catalog execute" violates the constitution (G1).

## 10. observability

- **Responsibility**: env-gated, metadata-only OTel overlay (`maybe_attach`), G4 ④ (`OTEL_EXPORTER_OTLP_ENDPOINT`).
- **AI cautions**: unconfigured, it MUST return the inner sink unchanged (G5); it MUST NOT mutate or swallow events, and MUST NOT become a required path.

## 11. ledger

- **Responsibility**: per-`(principal_id, month)` USD accumulation, atomic and exact; File/Sqlite/Postgres backends.
- **AI cautions**: money is `Decimal`, never float. Postgres `ON CONFLICT … RETURNING` is the only cross-process-atomic path (ADR 0010).

## 12. pricing

- **Responsibility**: pure token-usage → USD conversion (`PricingTable`); enforcement belongs to `budget`.

## Appendix: remaining packages

`skills` (advertised/governed through the Gateway), `plugins` (directory composition of skills + MCP + hooks), `inspect` (read-only post-hoc diagnostics; an event consumer): like toolkit/observability, they never execute tools, never re-emit events, and are default-off.
