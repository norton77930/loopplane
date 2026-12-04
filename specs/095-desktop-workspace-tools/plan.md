# Implementation Plan: Desktop Workspace Tools and In-Run Answers

**Branch**: `095-desktop-workspace-tools` | **Date**: 2026-12-04 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/095-desktop-workspace-tools/spec.md`; ADR 0023 (Accepted)

## Summary

Add `RuntimeConfig.workspace_tools`, default `None`. When set, host assembly
registers seven built-in tools through the existing allow-list wrapper and
installs fixed permission rules: `ask` for write and edit, `allow` for read,
list, search and ask-the-user; other tools are decided as before. A run is offered those tools
only when its session was opened with `workspace_bound=True`; the gateway
leaves them out of what the model is offered otherwise and itself denies a
call that arrives anyway. The desktop sidecar sets the config field,
passes `workspace_bound` from whether a workspace was resolved, and answers
approval and question frames while a submit is in flight under the lease that
submit holds. The renderer shows one line above the composer when no folder is
bound and passes the tool input to the approval dialog. No event or checkpoint
format, gateway stage order, or dependency changes.

## Technical Context

**Language/Version**: Python 3.12; TypeScript (Electron main and React renderer)
**Primary Dependencies**: none added
**Storage**: none. `workspace_bound` is passed at every open and resume and is not checkpointed.
**Testing**: pytest with `ScriptedModel` emitting tool calls; Vitest for the renderer and the Electron bridge; `desktop_capture.mjs` scenarios on the unpackaged app for the live states
**Target Platform**: the desktop app (Windows first; the sidecar code is platform-neutral)
**Project Type**: library host knob plus desktop sidecar and renderer
**Performance Goals**: an answer reaches the run within one second (SC-004); the descriptor filter does not await
**Constraints**: the sidecar imports nothing from `loopplane.tools` or `loopplane.gateway`; hosts that leave `workspace_tools` unset are unchanged; desktop RPC changes are additive
**Scale/Scope**: one config field, one `RunContext` boolean, one gateway keyword, one gateway method, one built-in gateway denial, two more bypassed sidecar methods, one renderer line, one dialog prop

## Constitution Check

Pre-research: one gate fired and was resolved by the maintainer. Post-design: PASS.

- I: the maintainer set the decisions, approved the spec and ADR 0023 before this plan.
- II/IX: built on the repository's own tools and rule language. No private reference material.
- III: no loop automation. The loop passes one boolean it already has in its context.
- IV: the boundary that moves is named in ADR 0023 D1, D3, D6 and D8. The sidecar still owns no tool code.
- V: registration, the descriptor filter, the permission decision and execution are all inside the gateway and its adapters. The sidecar and the renderer decide nothing.
- VI: no event added or changed. The dialog reads the input that `tool_call_started` already carries.
- VII: refusals are fixed sentences that name no path outside the bound folder.
- VIII: no new dependency or extra.
- X: each slice has a failing-first test; rollback is leaving `workspace_tools` unset in the sidecar, which restores today's behaviour.

§E assessment: gateway SPI gains one optional keyword on `register_adapter`
and one method, `descriptors_for`; the decide stage gains one built-in denial
for marked tools. The maintainer approved this shape on 2026-12-04 (ADR 0023
D8). `host.session` and `host.resume_session` gain one optional keyword. No
existing default, event schema, checkpoint schema, stage order or HTTP
contract changes.

## Project Structure

### Documentation (this feature)

`spec.md`, `checklists/requirements.md`, `mockups/`, `plan.md`, `research.md`,
`data-model.md`, `contracts/workspace-tools.md`, `quickstart.md`. `tasks.md`
comes from the tasks step.

### Source Code (repository root)

Runtime:

- `src/loopplane/host/config.py`: `WorkspaceToolsConfig` (no fields that select tools) and `RuntimeConfig.workspace_tools`; validation that it is not combined with `permission_rules`, or with any named `permission_mode`, `plan_mode` or a non-empty `browser_permission_modes` (a mode applied on top of the fixed rules has no settled meaning; review showed `acceptEdits` made reads ask), or with a host tool that already provides one of the seven names, or with any child-creating cap (`max_subagent_depth`, `max_background_tasks`, `max_schedules` or `max_swarm_members` above zero).
- `src/loopplane/host/assembly.py`: when the field is set, import the built-in adapter inside the function, wrap it with the existing `_AllowlistedAdapter` for the seven names, register it as bound-workspace-only, and build the fixed `PermissionRuleSet`. No child host is ever built from such a config, because validation refuses the child-creating caps.
- `src/loopplane/context.py`: `RunContext.workspace_bound: bool = False`.
- `src/loopplane/controller/controller.py`: `create_session` and `resume` accept `workspace_bound`; `drive` stamps it on the context.
- `src/loopplane/host/host.py`: `session` and `resume_session` accept and forward `workspace_bound`; `workspace_bound=True` with no `working_scope` is refused.
- `src/loopplane/gateway/gateway.py`: `register_adapter(adapter, *, workspace_bound_only=False)` marks every tool of an adapter (research R12); new `descriptors_for(principal_id, *, workspace_bound)` calls `descriptors` and leaves marked tools out for an unbound run; the decide stage denies a marked call on an unbound run before any policy or approval. `descriptors` is unchanged.
- `src/loopplane/loop/loop.py`: `_assemble` calls `descriptors_for` with the context's boolean at its one listing call.
- `src/loopplane/governance/`: no change. The denial lives in the gateway so that a mark cannot exist without it.

Desktop:

- `apps/desktop/sidecar/bridge.py`: `desktop_runtime_config` sets `workspace_tools`; the `serve_rpc` bypass predicate also admits the two answer methods while a submit runs.
- `apps/desktop/sidecar/methods/interaction.py`: `_resolve_scope` reports whether a workspace was resolved; open and resume pass it as `workspace_bound` (research R11: the desktop resumes before every follow-up run, so submit is unchanged); the answer methods are admitted under the running submit's lease instead of acquiring their own and still refuse when backup or restore owns the lease. The `scope` field is not changed (research R5).
- `apps/desktop/sidecar/interaction.py`: `create_interactive` and `resume_interactive` accept `workspace_bound` and forward it to the host.
- `apps/desktop/sidecar/mutation_lease.py`: one read-only query, "does this owner hold the lease", if the existing API cannot express the admission.
- `apps/desktop/src/App.tsx` and `apps/desktop/src/i18n.tsx`: the line above the composer and its two strings; the folder-unavailable state; `input` passed to the approval dialog.
- `packages/cowork-presentation`: only if the dialog needs a bounded rendering of long input (research R7).

Tests:

- `tests/unit/test_workspace_tools_config.py` and `tests/unit/test_workspace_bound_run.py` (new), `tests/contract/test_tool_gateway.py`, `tests/contract/test_import_matrix.py` (allow `loopplane.tools.internal` function-scoped in `host`), `tests/contract/test_desktop_boundary.py` (unchanged, must stay green), `tests/integration/test_desktop_sidecar.py` (answer during a submit), `tests/unit/test_desktop_interaction_methods.py`, `tests/unit/test_desktop_backup.py` (unchanged, must stay green), `apps/desktop/src/__tests__/App.test.tsx`, `apps/desktop/src/__tests__/i18n.test.tsx`.

**Structure Decision**: the config field is declarative and lives in
`host/config.py`, which imports no tool module. Only `host/assembly.py` imports
the adapter, inside a function, as the boundary tests already allow for that
file. The bound flag is a `RunContext` boolean because the descriptor list is
built per run from the context and nothing else distinguishes a chosen folder
from a fallback scope. It is passed, not stored, so the checkpoint is untouched.

## Slices and order

1. Runtime seam: `RunContext.workspace_bound`, the gateway mark, `descriptors_for`, the built-in denial, the loop call. Evidence: machine. Risk: R1 (gateway SPI) → code review and architecture review.
2. Host entry point: config field, assembly, rules, import-matrix entry. Depends on 1. Evidence: machine and review.
3. Sidecar wiring: config, `workspace_bound` at open and resume. Depends on 2. Evidence: machine.
4. In-run answers: bypass, lease admission. Independent of 1 to 3 in code; shares `methods/interaction.py` with 3, so it runs after 3. Evidence: machine and review (lifecycle).
5. Renderer: the no-folder line (visual gates against `mockups/`), dialog input. Depends on 3 for live states. Evidence: visual and live.
6. Live acceptance on the unpackaged app for user stories 1 to 5, then the acceptance report.

Slices 1 to 4 change how approval and tool authorization behave, so each goes
to the implementer at high effort and is reviewed before the next starts.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|--------------------------------------|
| Spec FR-022 originally forbade any loop change | FR-002 needs a per-run descriptor list and the list is built per host | Deny-only keeps the loop untouched but the model spends a turn on a call that can only be refused; a second host doubles lifecycle work. Maintainer ruling 2026-12-04; FR-022 reworded. |

## Post-design Constitution Check

PASS. The design uses the structure above. The SPI change is the approved
registration keyword and listing method. A first version (a keyword on
`descriptors` plus a governance policy) was replaced after review because the
mark did not enforce itself and an overriding subclass could break.
