# Data Model: Desktop Workspace Tools and In-Run Answers

Nothing here is persisted. No checkpoint, event or profile record changes.

## WorkspaceToolsConfig (host configuration)

- Declarative value on `RuntimeConfig.workspace_tools`; default `None`.
- Carries no tool names: the set is fixed by the host (ADR 0023 D2).
- Validation: rejected together with `permission_rules`, and with `permission_mode` `acceptEdits` or `bypassPermissions`.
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
| anything else | — | deny |

## Run binding

- `RunContext.workspace_bound: bool`, default `False`.
- Set by the host caller at session open and at every resume. Not stored.
- `True` only when the desktop resolved a workspace for the session. A fallback scope never sets it.
- Read in two places: the descriptor listing (tools left out when `False`) and the decide policy (call denied when `False`).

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
4. the request id is pending for that run;
5. for an approval, `scope` is `once`.

Failing 1 to 3 refuses busy or invalid state as today; failing 4 or 5 refuses with no effect.

## Renderer state

- No-folder line: shown when the conversation has no bound workspace; absent otherwise. Same condition as the existing `sidebar.noFolder` text.
- Approval dialog input: the pending approval's tool input from the shared chat state.
