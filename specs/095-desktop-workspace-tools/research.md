# Research: Desktop Workspace Tools and In-Run Answers

Findings come from reading the repository on 2026-12-04. Items marked
**to verify** are checked by a test in the first task that touches them.

## R1 — Where tools are missing

- Decision: set a new opt-in config field in the sidecar's runtime config.
- Rationale: `apps/desktop/sidecar/bridge.py` `desktop_runtime_config` passes a model, storage and capability management only. `RuntimeConfig.tools` and `tool_adapters` default to empty, and assembly registers only those. The gateway answers an unregistered name with "unknown tool".
- Alternatives considered: passing `tool_adapters` from the sidecar; rejected because the sidecar may not import `loopplane.tools` (083 FR-016, `tests/contract/test_desktop_boundary.py`).

## R2 — Offering a subset of the built-in adapter

- Decision: reuse `_AllowlistedAdapter` in `src/loopplane/host/assembly.py` for `read_file`, `glob_files`, `search_files`, `grep`, `write_file`, `edit_file`, `ask_user`.
- Rationale: the built-in adapter has no selection argument and also describes `run_command`, `exit_plan_mode`, `todo_write` and `notebook_edit`. The wrapper already exists for child hosts and already satisfies the audit in `tests/contract/test_tool_gateway.py` that forbids the text `.invoke(` outside the gateway.
- Alternatives considered: a selection argument on the built-in adapter; rejected as a second mechanism for the same thing.

## R3 — Offering tools per run

- Decision: `RunContext.workspace_bound`, a mark on the registered tools, a new `ToolGateway.descriptors_for` that filters by the mark, and a denial inside the gateway's decide stage.
- Rationale: `loop.py` `_assemble` calls `gateway.descriptors(principal_id)`; the list is per host plus per principal. Plan mode (038) does not filter descriptors, it denies at the decide stage. `working_scope` is always set: an unbound desktop session gets the profile root, and the host otherwise falls back to the current directory, so the scope cannot tell a chosen folder from a fallback.
- Alternatives considered: deny-only at the decide stage; a second host without tools. Both rejected by the maintainer on 2026-12-04 (ADR 0023).
- The denial is inside the gateway, not in a composed policy: review of a first version showed that a marked tool on a gateway without the policy executed on an unbound run. A keyword on `descriptors` was dropped because a subclass overriding `descriptors` with the old signature would break.
- **To verify with a real provider**: a conversation that used a tool and continues unbound sends tool-call history with no tool definitions. Whether the provider accepts that request is not shown by scripted-model tests.

## R4 — Permission rules

- Decision: a fixed `PermissionRuleSet` with `ask` for `write_file` and `edit_file`, `allow` for the four read-only tools and `ask_user`, default `allow` so that tools outside the set keep the decision the host gave them before (maintainer ruling 2026-12-04).
- Rationale: the rule language (039) combines deny over ask over allow and its `ask` path calls the existing approval request. With no reviewer attached, `ask` denies; `host.session` always attaches one.
- Alternatives considered: `permission_mode`; rejected because no named mode asks for edits every time while allowing reads.
- Found in Phase 3: the desktop host registers managed MCP and skill tools per principal and allows them today; a default-deny set would have denied them. `run_command` is not registered on such a host and is answered as an unknown tool.

## R5 — "Every time"

- Decision: the desktop RPC is not changed. The guarantee is kept in the runtime: an approval for a workspace tool is never remembered. The renderer offers no "for this session" choice.
- Rationale: refusing `scope: "session"` would change the meaning of an existing field (FR-024). The rule language's `ask` path (`governance/rule_dsl.py` `_escalate`) requests an approval and does not write the session approval memory. The memory is read and written only by the approval boundary in `approval/approval.py`, keyed by tool name.
- **To verify**: that the approval boundary does not also ask for `write_file` or `edit_file` (one dialog per call, not two), and that an answer with `scope: "session"` leaves the next write asking. If the boundary does ask, the fix is in host assembly for this rule set, not in the RPC.

## R6 — Why an answer blocks today

- Decision: admit the two answer methods while a submit runs, under the lease the submit holds.
- Rationale: `serve_rpc` in `bridge.py` runs frames through one in-order worker and starts a separate task only for `interaction.cancel` while a submit runs. The answer methods acquire the profile mutation lease with their own mutation id; the lease is re-entrant only for the same owner and the same identity, so they would get busy. The broker waits for an answer with no timeout.
- Admission rule: the frame's subscription owns the interaction lease, its run is active, and the profile mutation lease is held by the interaction owner. If backup or restore owns or reserved the lease, the answer is refused busy as today (`tests/unit/test_desktop_backup.py` keeps passing unchanged).
- Unknown, repeated or stale request ids are already refused by the broker (it returns false); the method maps that to a refusal with no effect.
- Alternatives considered: releasing the lease while a run waits for an answer; rejected because backup or restore could then start in the middle of a run.

## R7 — What the approval dialog can show

- Decision: pass the pending approval's tool input to the dialog; no event change.
- Rationale: the `approval_requested` event carries only a 200-character summary, but `tool_call_started` carries the full input and the shared chat state already prefers it for the pending approval. The dialog component accepts an `input` prop; the desktop passes only the tool name today.
- **To verify**: how the shared dialog renders long content; if it does not bound it, add a bounded view that states how much is hidden (spec edge case).

## R8 — Import boundaries

- Decision: add `loopplane.tools.internal` to the function-scoped imports allowed for `host` in `tests/contract/test_import_matrix.py`. Nothing else in the boundary tests changes.
- Rationale: `tests/contract/test_tools_boundary.py` already allows `host/assembly.py` to import `loopplane.tools` inside a function; the matrix lists the specific modules and does not list `internal` yet.

## R9 — How the renderer knows a folder is bound

- Decision: use the renderer's existing bound-workspace state; add no RPC field.
- Rationale: the renderer already selects a workspace from `workspace.list`, sends its id on run and resume, and shows `sidebar.noFolder` when none is bound. The new line is shown under the same condition.
- **To verify**: that the Electron bridge forwards the workspace id unchanged to the sidecar parameter (traced only as far as the renderer call).

## R11 — Binding a folder in the middle of a conversation

- Decision: a workspace bound or changed between two messages applies to the next submit (FR-005) because the desktop resumes the session with the current workspace id before every follow-up run; open and resume pass `workspace_bound`. `interaction.submit` gains no parameter and the sidecar does not re-open a session (maintainer ruling 2026-12-04).
- Rationale: the renderer calls resume only when the transport has no active session, and passes the workspace id on every run. The scope and `workspace_bound` are fixed when the subscription is created or resumed.
- Verified in Phase 4: the Electron submit handler forwards no workspace id; `apps/desktop/src/sidecar.ts` resumes on every follow-up run with the current workspace id. A first plan (re-open inside submit) was dropped: it needed a new RPC parameter and a lease re-open with its own failure and cancel states, for a path the desktop never takes. A client that keeps one subscription for several submits changes workspace by resuming.

## R12 — Marking tools that come from an adapter

- Decision: `register_adapter` gains an optional `workspace_bound_only` keyword stored on each registered tool.
- Rationale: the gateway registers every descriptor of an adapter in one loop, so one keyword marks the whole wrapped set.

## R10 — Test doubles

- Decision: extend the submit-in-flight integration test with a scripted model that emits one `write_file` call, a host built with `workspace_tools`, and a session opened with `workspace_bound=True`.
- Rationale: the existing test's model emits text only, so it cannot raise an approval. `ScriptedModel` can emit tool calls (`tests/integration/test_us1_tool_run.py`).
