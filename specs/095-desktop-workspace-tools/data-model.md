# Data Model: Desktop Workspace Tools and In-Run Answers

Nothing here is persisted. No checkpoint, event or profile record changes.

## WorkspaceToolsConfig (host configuration)

- Declarative value on `RuntimeConfig.workspace_tools`; default `None`.
- Carries no tool names: the set is fixed by the host (ADR 0023 D2).
- Validation: rejected together with `permission_rules`, with any named `permission_mode`, with `plan_mode`, with a non-empty `browser_permission_modes`, with a host tool or adapter that already provides one of the seven names, and with `max_subagent_depth`, `max_background_tasks`, `max_schedules` or `max_swarm_members` above zero (a child host would otherwise inherit the field with no settled rule set).
- Effect when set: the seven workspace tools are registered as bound-workspace-only and the fixed rules are installed.

## Workspace tool set (fixed)

| Tool | Kind | Decision |
|------|------|----------|
| `read_file` | read | allow |
| `glob_files` | read | allow |
| `search_files` | read | allow |
| `grep` | read | allow |
| `write_file` | change | ask every time |
| `edit_file` | change | ask every time |
| `ask_user` | question | allow |
| anything else | — | not decided by these rules; as the host decided before |

An approval for `write_file` or `edit_file` covers one call. It is never
written to the session approval memory, whatever scope the answer carries.

## Run binding

- `RunContext.workspace_bound: bool`, default `False`.
- Set by the host caller at session open and at every resume. The desktop resumes before every follow-up run, so a workspace bound, changed or removed between two messages applies to the next one. Not stored.
- `True` only when the desktop resolved a workspace for the session. A fallback scope never sets it: the host refuses `True` without a `working_scope`. One-shot runs, forked sessions and child hosts are always `False`.
- Read in two places, both in the gateway: `descriptors_for` (marked tools left out when `False`) and the decide stage (marked call denied when `False`).

## Pending request

- Identity: the broker's request id, created when the run asks.
- Owner: one run of one session; in the desktop, the subscription that owns the interaction lease.
- States: `pending` → `answered` | `cancelled` | `ended with the run`.
- An answer is accepted only in `pending`. Every other state refuses with no effect, including a repeat of an accepted answer.

## Answer admission (desktop sidecar)

An answer frame is handled while a submit runs when all hold:

1. the frame's subscription owns the interaction lease;
2. that subscription's run is active;
3. the profile mutation lease is held by the interaction owner, not by backup or restore;
4. the request id is pending for that run.

Failing 1 to 3 refuses busy or invalid state as today; failing 4 refuses with no effect.

## Renderer state

- No-folder line: shown when the conversation has no bound workspace; absent otherwise. Same condition as the existing `sidebar.noFolder` text.
- Folder unavailable: shown when the bound folder can no longer be used.
- Approval dialog input: the pending approval's tool input from the shared chat state.
