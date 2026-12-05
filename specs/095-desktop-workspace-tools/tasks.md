# Tasks: Desktop Workspace Tools and In-Run Answers

**Input**: spec, plan, research, data-model, contract and quickstart in this directory; ADR 0023.
**Tests**: Required. Every implementation task follows a test task that fails first for the stated reason.
**Scope**: One active writer per shared file. Phases 2 to 5 change tool authorization or approval behaviour: each goes to the implementer at high effort and is reviewed before the next phase starts. No push, release or merge without the maintainer. Do not mark Verified in this pass.

## Phase 1: Specify and plan

- [x] T001 Write `spec.md`, `checklists/requirements.md`, `mockups/`, `plan.md`, `research.md`, `data-model.md`, `contracts/workspace-tools.md` and `quickstart.md`; accept `docs/adr/0023-desktop-workspace-tools.md` before any implementation (FR-025).
- [x] T002 Point `.specify/feature.json` at this directory. The managed agent-context script could not parse its config, so `AGENTS.md` and `CLAUDE.md` still name an earlier plan; the block is not hand-edited.
- [x] T003 Write the acceptance file `.claude/acceptance/desktop-workspace-tools.json` (git-ignored) with one gate per phase check below, the `visual` gates for the two mock states in two locale and theme pairs, the `live` gates for quickstart scenarios 1 to 9, the `review` gates of T010, T016, T030 and the `human` gate for merge.

## Phase 2: Runtime seam (blocks every story)

- [x] T004 Add failing tests in `tests/contract/test_tool_gateway.py`: tools of an adapter registered with `workspace_bound_only=True` are listed by `descriptors()` and `descriptors_for(workspace_bound=True)` and left out by `descriptors_for(workspace_bound=False)`; unmarked and principal-scoped tools are listed in all three; a subclass that overrides `descriptors` with its old signature is honoured by `descriptors_for` (FR-002, FR-022, FR-023).
- [x] T005 Add failing tests in `tests/contract/test_tool_gateway.py`: on a gateway with the default decider, a marked call on a run whose `RunContext.workspace_bound` is false is denied with one fixed sentence that names no path, before any policy or approval request, and nothing executes; a bound run executes; a denied marked call in a parallel batch leaves the other calls as they are today (FR-002, FR-003).
- [x] T006 Add a failing test in `tests/unit/test_workspace_bound_run.py` (new): a `ScriptedModel` run on a session opened without `workspace_bound` receives a model request with no marked tool descriptors; a session opened with `workspace_bound=True` receives them; `resume_session` without the keyword receives none; one-shot `host.run` and a forked session are unbound; `workspace_bound=True` with no `working_scope` is refused; the listing after a summarized compaction is filtered too (FR-002, FR-005).
- [x] T007 Add `RunContext.workspace_bound` in `src/loopplane/context.py`; accept and forward `workspace_bound` in `src/loopplane/controller/controller.py` (`create_session`, `resume`, the `RunContext` built in `drive`) and in `src/loopplane/host/host.py` (`session`, `resume_session`). Rerun T006 as far as it can pass.
- [x] T008 Add the `workspace_bound_only` keyword to `register_adapter` and the method `descriptors_for` in `src/loopplane/gateway/gateway.py`, leaving `descriptors` unchanged; call `descriptors_for` with the context's boolean at the existing listing call in `src/loopplane/loop/loop.py` `_assemble`. Rerun T004 and T006.
- [x] T009 Add the built-in denial at the start of the decide stage in `src/loopplane/gateway/gateway.py`. Rerun T005.
- [x] T010 Review gate: `code-reviewer` and `architecture-reviewer` on the diff of T007 to T009 (gateway SPI, ADR 0023 D3 and D8). Record dispositions; fix Important findings before Phase 3.

## Phase 3: Host entry point (blocks every story)

- [x] T011 Add failing tests in `tests/unit/test_workspace_tools_config.py` (new): with `workspace_tools` set, exactly `read_file`, `glob_files`, `search_files`, `grep`, `write_file`, `edit_file`, `ask_user` are registered and marked, and `run_command` is not; unset registers nothing; combining it with `permission_rules`, or with `permission_mode` `acceptEdits` or `bypassPermissions`,; combining it with `max_subagent_depth`, `max_background_tasks`, `max_schedules` or `max_swarm_members` above zero is a config error too (FR-001, FR-004, FR-023).
- [x] T012 Add failing run tests in the same file with `ScriptedModel`: read inside the scope completes with no approval request; a path that leaves the scope through `..`, an absolute path, a link or another drive is refused and nothing outside is read; a file that is not valid UTF-8 is refused with one fixed sentence; `write_file` raises an approval request, creates the file on allow and creates nothing on deny, and the run continues after a denial; a second `write_file` in the same run asks again after the first was allowed, also when the first answer carried scope `session`; each call raises exactly one approval request; `ask_user` is allowed under the fixed rules; a tool outside the fixed set keeps the decision the host gave it before (managed skill and MCP tools still run); `run_command` is not registered and is answered as an unknown tool, with wording that differs from the not-bound sentence; `write_file` on a run with no reviewer attached is denied and creates nothing (FR-003, FR-007, FR-011, FR-008, FR-010, research R4 and R5).
- [x] T013 Add `WorkspaceToolsConfig` and `RuntimeConfig.workspace_tools` with validation in `src/loopplane/host/config.py`.
- [x] T014 In `src/loopplane/host/assembly.py`, when the field is set: import the built-in adapter inside the function, wrap it with `_AllowlistedAdapter`, register it marked, and build the fixed `PermissionRuleSet`. Rerun T011 and T012.
- [x] T015 Add `loopplane.tools.internal` to the function-scoped imports of `host` in `tests/contract/test_import_matrix.py`; run `tests/contract/test_tools_boundary.py`, `tests/contract/test_import_matrix.py` and `tests/contract/test_tool_gateway.py` and confirm no other boundary entry changed.
- [x] T016 Review gate: `code-reviewer` on the diff of T013 to T015 (authorization rules, every-time approval). Record dispositions; fix Important findings before Phase 4.

## Phase 4: User Story 1 — Read and search the bound folder (P1)

**Goal**: a conversation with a bound folder reads and searches it without approval.
**Independent test**: quickstart scenarios 2 and 3.

- [x] T017 [US1] Add failing tests in `tests/unit/test_desktop_interaction_methods.py`: open and resume with a resolved `workspace_id` call the host with `workspace_bound=True`; without one they call it with `workspace_bound=False` even though a scope (the profile root) is passed (FR-002, FR-005, ADR 0023 D3).
- [x] T018 [US1] Add a failing test in `tests/integration/test_desktop_sidecar.py`: through `serve_rpc`, a bound session whose scripted model calls `read_file` ends with a completed tool step and the file content, with no "unknown tool" text (SC-001); an unbound session's model request carries no tool descriptors (FR-001, FR-020).
- [x] T019 [US1] Add a failing test in `tests/integration/test_desktop_sidecar.py`: when the bound folder was removed after binding, a tool step is refused with a reason that names no outside path, and the next plain message completes (FR-006). T021 makes it pass; if it passes before T021's change, record that and change nothing for it.
- [x] T020 [US1] Add a failing test in `tests/integration/test_desktop_sidecar.py`: a conversation opened with no workspace and resumed with a workspace id before its next submit is offered the tools on that submit; resuming with another workspace confines the following submit to the new folder; resuming with none offers no tools (FR-005, research R11). T021 makes it pass.
- [x] T021 [US1] Set `workspace_tools` in `desktop_runtime_config` in `apps/desktop/sidecar/bridge.py`; make `_resolve_scope` in `apps/desktop/sidecar/methods/interaction.py` report whether a workspace was resolved and pass it as `workspace_bound` at open and resume, through `create_interactive` and `resume_interactive` in `apps/desktop/sidecar/interaction.py`. `interaction.submit` is not changed (research R11). Rerun T017 and T018; run `tests/contract/test_desktop_boundary.py` unchanged (FR-021).
- [x] T048 [US1] Maintainer ruling 2026-12-04: a workspace is never the desktop profile folder, a folder that contains it, or a folder inside it. Failing tests first in `tests/unit/test_desktop_workspace.py` and `tests/integration/test_desktop_sidecar.py`, then the rule in `apps/desktop/sidecar/workspace.py`: `bind` and `relink` refuse such a folder; `resolve_path` refuses a stored one, and `revalidate` marks it as needing relink. The comparison is by name and by file identity, so a second spelling of the same folder is refused too. No refusal carries a path.
- [x] T049 [US1] Maintainer decision 2026-12-04: fix the intermittent Windows save failure inside this unit. Failing tests first in `tests/unit/test_desktop_atomic_replace.py`, then `apps/desktop/sidecar/atomic_replace.py`: on Windows a rename over a file another process briefly holds is retried a few times within a fixed limit and then fails with the first error; other systems are unchanged. `save_portable` in `apps/desktop/sidecar/profile.py` and `_save_bindings` in `apps/desktop/sidecar/workspace.py` use it; the bindings save takes a fresh temporary name each time and removes it on failure. The backup and restore rename sites are not changed.
- [x] T022 [US1] Add `read` and `outside` scenarios to `.claude/acceptance/tools/desktop_capture.mjs` and tool-call scripts to its scripted model; capture quickstart scenarios 2 and 3.

## Phase 5: User Story 3 — Approve or deny a file change (P1)

**Goal**: a write or edit waits for a decision that reaches the run in progress.
**Independent test**: quickstart scenarios 4, 5 and 6.

- [x] T023 [US3] Add a failing test in `tests/integration/test_desktop_sidecar.py`: through `serve_rpc`, a bound session's submit raises an approval for `write_file`; an `interaction.answerApproval` frame sent while the submit is in flight is answered before the submit ends; allow creates the file and the submit completes; deny creates nothing and the submit completes. The test fails today by timing out on the answer (FR-012, research R6).
- [x] T024 [US3] Add failing tests in `tests/unit/test_desktop_interaction_methods.py`: an answer from a subscription that does not own the run is refused; an unknown, repeated or stale `request_id` is refused with no effect; `scope: "session"` is accepted as before and remembers nothing; a second pane on the same conversation is refused and the owning pane's request stays pending; an answer with no submit in flight behaves as before (FR-013, FR-014, FR-024, research R5).
- [x] T025 [US3] Confirm `tests/unit/test_desktop_backup.py` still passes unchanged at every step of this phase: answers stay busy while backup or restore owns or reserved the lease (FR-017).
- [x] T026 [US3] Widen the bypass predicate in `serve_rpc` in `apps/desktop/sidecar/bridge.py` to the two answer methods while a submit runs.
- [x] T027 [US3] In `apps/desktop/sidecar/methods/interaction.py`, admit the answer methods under the running submit's lease per `data-model.md` "Answer admission", adding a read-only owner query to `apps/desktop/sidecar/mutation_lease.py` only if needed. Rerun T023 to T025.
- [x] T028 [US3] Add a failing test in `apps/desktop/src/__tests__/App.test.tsx`, then pass the pending approval's tool input to the approval dialog in `apps/desktop/src/App.tsx`: the dialog shows the tool name, the relative path and the content or the replaced and replacing text, bounds long content and states how much is hidden, and offers allow and deny only (FR-009, research R7).
- [x] T029 [US3] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx`: the transcript shows a tool step with its tool, its target and each outcome: completed, refused by the person, refused by scope, failed (FR-019). Fix a missing outcome in `packages/cowork-presentation/src/state/chat.ts` or `apps/desktop/src/App.tsx`; if all four already show, record that and change nothing.
- [x] T030 [US3] Review gate: `code-reviewer` on the diff of T026 and T027 (lease lifecycle, concurrency with cancel and with backup and restore). Record dispositions; fix Important findings before Phase 6.
- [x] T050 [US3] Maintainer decision 2026-12-05: the approval dialog opens with keyboard focus on Deny, so Enter on a fresh dialog does not approve a write. Failing tests first in `apps/desktop/src/__tests__/App.test.tsx` and `packages/cowork-presentation/src/__tests__/decision-dialogs.test.tsx`, then an optional `initialFocus` prop on `packages/cowork-presentation/src/components/ApprovalDialog.tsx` (default unchanged, so the web app is unchanged) set to deny in `apps/desktop/src/App.tsx`.
- [x] T051 [US3] Maintainer decision 2026-12-05: quitting with an approval or question pending ends the run. At stdin end or on `system.shutdown` the sidecar cancels the submit in flight as `interaction.cancel` does (a pending write is denied, a question goes unanswered) and refuses later submits, keeping frame order. Failing tests first in `tests/integration/test_desktop_sidecar.py`, then `apps/desktop/sidecar/bridge.py` and `apps/desktop/sidecar/methods/interaction.py`.
- [x] T052 [US3] Maintainer decision 2026-12-05: teardown survives a parent that stopped reading. A failed notification write during teardown is dropped, every teardown step runs with its failure contained, the profile owner is always released, and the entrypoint exits 0 when only the parent went away. Failing tests first in `tests/integration/test_desktop_sidecar.py` and `tests/unit/test_desktop_shutdown.py`, then `apps/desktop/sidecar/bridge.py`.
- [x] T053 [US3] Live finding 2026-12-05 (quit with an approval dialog open never finished): the pre-shutdown MCP material flush queued `mcp.list` behind the submit waiting for a person, so `system.shutdown` was never sent. The quit path now waits at most `SHUTDOWN_FLUSH_DEADLINE_MS` (2000 ms) for the flush, then shuts down. Failing tests first in `apps/desktop/electron/__tests__/mcp-oauth.test.ts` and `apps/desktop/src/__tests__/main-security.test.ts`, then `apps/desktop/electron/mcp-oauth-controller.ts` and `apps/desktop/electron/main.ts`.
- [x] T031 [US3] Add `approve`, `deny` and `twowrites` scenarios to `desktop_capture.mjs`; capture quickstart scenarios 4, 5 and 6 and read the files back from the scratch folder.

## Phase 6: User Story 2 — See why tools are unavailable (P1)

**Goal**: a conversation with no bound folder explains itself.
**Independent test**: quickstart scenario 1.

- [x] T032 [US2] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx` and `apps/desktop/src/__tests__/i18n.test.tsx`: with no bound workspace the line above the composer shows the off statement, the reason and the bind action in English and Traditional Chinese; with a bound workspace it is absent; activating the action starts the existing bind flow (FR-018).
- [x] T033 [US2] Add the two strings to `apps/desktop/src/i18n.tsx` and render the line in `apps/desktop/src/App.tsx` under the same condition as `sidebar.noFolder`. Rerun T032.
- [ ] T034 [US2] Add a `nofolder` scenario to `desktop_capture.mjs`; capture quickstart scenario 1 in both locale and theme pairs, plus the bound state, for the `visual` gates against `mockups/`.
- [x] T035 [US2] Add a failing test in `apps/desktop/src/__tests__/App.test.tsx`, then show the bound folder as unavailable in `apps/desktop/src/App.tsx` and `apps/desktop/src/i18n.tsx` when a tool step is refused because the folder cannot be used (spec edge case, FR-006). No mock exists for this state: its gate is `live` with the criterion "the window names the folder and says it cannot be used".

## Phase 7: User Story 4 — Answer a question (P2)

**Goal**: a question answered during a run continues the run.
**Independent test**: quickstart scenario 7.

- [x] T036 [US4] Add a failing test in `tests/integration/test_desktop_sidecar.py`: an `interaction.answerQuestion` frame sent while the submit is in flight reaches the run and the reply uses the answer (FR-012). It passes with T026 and T027 if they are complete; if it does not, fix in `apps/desktop/sidecar/methods/interaction.py`.
- [ ] T037 [US4] Add a `question` scenario to `desktop_capture.mjs`; capture quickstart scenario 7 in both locale and theme pairs.

## Phase 8: User Story 5 — Cancel while a dialog is waiting (P2)

**Goal**: cancel with a pending request leaves no change and an idle composer.
**Independent test**: quickstart scenario 8.

- [x] T038 [US5] Add failing tests in `tests/integration/test_desktop_sidecar.py`: `interaction.cancel` while an approval is pending ends the submit as cancelled, creates no file, and a following submit completes; closing the subscription with a pending request has the same result (FR-015, FR-016).
- [x] T039 [US5] Add a failing test in `tests/integration/test_desktop_sidecar.py`: after the sidecar process ends with an approval pending and starts again on the same profile, resuming the conversation raises no approval request and no file was created (FR-016).
- [x] T040 [US5] Fix what T038 and T039 show in `apps/desktop/sidecar/methods/interaction.py` or `apps/desktop/src/App.tsx` (the dialog must close on the cancelled outcome). If both pass without a change, record that in the evidence and change nothing.
- [ ] T041 [US5] Add a `canceldialog` scenario to `desktop_capture.mjs`; capture quickstart scenario 8.

## Phase 9: Acceptance and record

- [ ] T042 Capture quickstart scenario 9 (ten approved writes in one launch; SC-007). Run quickstart scenario 10 with a real provider if the maintainer supplies one; otherwise record it as not run and raise it.
- [x] T043 Add repeated-trial tests in `tests/integration/test_desktop_sidecar.py`, 20 trials each through `serve_rpc`: a denied write leaves the folder unchanged (SC-002); a path outside the folder is refused and nothing outside is read or written (SC-003); the run continues within one second of an approval answer and of a question answer (SC-004); after cancel with a pending approval the next submit completes within two seconds (SC-005).
- [ ] T044 Planned final verification by `test-analyst` on the final tree: the three command groups of `quickstart.md`, the whole `tests/contract` suite from PowerShell, `tsc --noEmit` in `apps/desktop` and `packages/cowork-presentation`, Ruff check and format. No test outside this feature's files is edited to pass (SC-008).
- [ ] T045 `acceptance-verifier` judges the `visual` gates against `mockups/` and the `live` gates of scenarios 1 to 9 on the captures of the final tree, including whether the no-folder line alone tells why tools are off and what to do (SC-006).
- [ ] T046 Publish the acceptance report page: source mock, capture and verdict per state, the result per usability statement, and the states nobody captured (packaged build, a folder removed during a run).
- [x] T047 Document the feature in `CHANGELOG.md`, `docs/capabilities.md` and `docs/loopplane-agent-board.md` (status Implemented), and write `implementation-evidence.md` in this directory.

## Dependencies

- Phase 2 → Phase 3 → Phase 4. Phases 5 to 8 need Phase 4 (`workspace_tools` set in the sidecar).
- Phase 5 before Phases 7 and 8 (they reuse the answer path). Phase 6 is independent of Phase 5 after Phase 4.
- `apps/desktop/sidecar/methods/interaction.py` is edited in T021, T027 and possibly T036 and T040: one writer at a time.
- `apps/desktop/src/App.tsx` is edited in T028, T033 and possibly T029 and T040: one writer at a time.
- `desktop_capture.mjs` scenarios (T022, T031, T034, T037, T041, T042) share one script and one debugging port: run captures one at a time.

## Parallel opportunities

- T004, T005 and T006 are different test files and can be written together.
- After Phase 4, Phase 6 (renderer only) can run beside Phase 5's sidecar tasks T023 to T027, as long as T028 waits for T033 or the reverse.

## Implementation strategy

MVP is Phases 2 to 4: a bound conversation can read and search, and an unbound
one is offered nothing. Nothing can be written at that point: write and edit already ask and, until
Phase 5, an approval cannot be answered. A run that requests a write then
waits until the person cancels it, so Phases 2 to 4 are not shipped without
Phase 5. Phase 5 makes changes possible; Phase 6 makes the unbound state
explain itself. Phases 7 and 8 complete the answer path.
