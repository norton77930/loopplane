# Tasks: Desktop Workspace Tools Polish

**Input**: spec, plan, research, data-model, contract and quickstart in this directory.
**Tests**: Required (constitution X). Every implementation task follows a test task that fails first for the stated reason.
**Scope**: One active writer per shared file. `apps/desktop/src/App.tsx` and `apps/desktop/src/i18n.tsx` are edited by Phases 3 to 7, so those phases run one at a time. No push, release or merge without the maintainer. Do not mark Verified in this pass.

## Phase 1: Specify and plan

- [x] T001 Write `specs/096-desktop-tools-polish/spec.md`, `checklists/requirements.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/desktop-tools-polish.md` and `quickstart.md`; record the maintainer's ruling of 2026-12-08 on research R5 in `spec.md` (Clarifications, FR-024).
- [x] T002 Write the acceptance file `.claude/acceptance/desktop-tools-polish.json` (git-ignored): one `machine` gate per phase check below; `live` gates for quickstart scenarios 1 to 8 in English and Traditional Chinese, each naming its fixture data and the usability statement it judges (U1 in scenario 1, U2 in scenario 4, U3 in scenario 2, U4 in scenario 7); the `review` gates of T044; a gate for the acceptance report of T041; the `human` gate for merge.

## Phase 2: Shared seams (blocks US1 and US5)

- [x] T003 [P] Add failing tests in `packages/cowork-presentation/src/__tests__/tool-rows.test.tsx`: with `describeToolRow` passed, a tool row shows the returned label and, in its detail, the returned reason; with the prop absent, the rows for success, failure, denied and outside-the-folder show exactly today's words (FR-007).
- [x] T004 [P] Add failing tests in `packages/cowork-presentation/src/__tests__/focus-trap.test.tsx` (new): with the new options the hook wraps Tab and Shift+Tab, does not handle Escape and does not move the first focus; with no options it behaves as today.
- [x] T005 [P] Add failing tests in `packages/cowork-presentation/src/__tests__/decision-dialogs.test.tsx`: `ApprovalDialog` and `QuestionDialog` with `trapFocus` keep focus inside over twenty Tab and twenty Shift+Tab presses, Escape still denies in the approval dialog and still does what it does today in the question dialog, and the approval dialog still starts on the control named by `initialFocus`; without `trapFocus` both behave as today (FR-022).
- [x] T006 Add the optional prop `describeToolRow` to `packages/cowork-presentation/src/components/MessageList.tsx` and export its type from `packages/cowork-presentation/src/index.ts`. Rerun T003.
- [x] T007 Add the options to `packages/cowork-presentation/src/hooks/useFocusTrap.ts`, defaults unchanged. Rerun T004.
- [x] T008 Add the optional prop `trapFocus` to `packages/cowork-presentation/src/components/ApprovalDialog.tsx` and `packages/cowork-presentation/src/components/QuestionDialog.tsx`. Rerun T005.
- [x] T009 Run `npm test -w @loopplane/web` and `npm run typecheck -w @loopplane/web` with no test file of `apps/web` changed; `git diff --stat -- apps/web packages/cowork-presentation/src/vocabulary.ts` must be empty (FR-007, SC-008).

## Phase 3: User Story 1 — Know what happened in each tool step (P1)

**Goal**: every tool step row shows one of five agreed words, and known reasons appear in Traditional Chinese.
**Independent test**: quickstart scenarios 2 and 3.

- [x] T010 [P] [US1] Add failing tests in `apps/desktop/src/__tests__/toolOutcome.test.ts` (new) for the rules of research R1, one case each: success → completed; reason `denied by reviewer` → refusedByYou, with and without the in-memory denied flag; a scope refusal → refusedOutside; reason `reviewer disconnected` → cancelled; the unanswered-question reason → cancelled; a step with no result while the run was cancelled in this window → cancelled; the repair reason → failed; any other failure → failed (FR-001 to FR-004).
- [x] T011 [P] [US1] Create `apps/desktop/src/__tests__/fixtures/runtime-reasons.json` with one sample per reason of research R2 (text, the expected captured parts, the expected Traditional Chinese sentence), and add failing tests in `apps/desktop/src/__tests__/reasons.test.ts` (new): every sample is translated to its expected sentence; a path with spaces, non-ASCII letters and a drive prefix is kept unchanged; an unknown reason is returned as written; in English every reason is returned as written (FR-005, FR-006).
- [x] T012 [P] [US1] Add a failing test in `tests/contract/test_desktop_reason_fixture.py` (new): each sample text in the fixture equals what the runtime produces from its own constants and functions (`loopplane.tools.internal`, `loopplane.gateway.gateway`, `loopplane.approval.approval`, `loopplane.approval.interactions`, `loopplane.checkpoint.rebuild`) for the sample's parts, and every reason listed in FR-005 has at least one sample. The test imports the runtime only; it reads the fixture as a file.
- [x] T013 [US1] Create `apps/desktop/src/toolOutcome.ts`. Rerun T010.
- [x] T014 [US1] Create `apps/desktop/src/reasons.ts`. Rerun T011 and T012.
- [x] T015 [US1] Add the five outcome words in both languages to `apps/desktop/src/i18n.tsx` and extend `apps/desktop/src/__tests__/i18n.test.tsx`: both dictionaries hold the five keys with the words of the spec's Clarifications, the fixed control names of the packaged smoke are unchanged, and the English no-folder line is exactly "File tools are off. Bind a folder so I can read and change the files in it." (FR-023).
- [x] T016 [US1] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx`: a transcript with the five kinds of step shows the five words in each language; a write whose approval dialog was open when Stop run was used shows Cancelled, not Failed; replaying the same recorded results as a reopened conversation shows the same words (FR-002, FR-004, SC-001).
- [x] T017 [US1] In `apps/desktop/src/App.tsx`, pass `describeToolRow` built from `toolOutcome.ts` and `reasons.ts`, and mark steps without a result as cancelled when the run is cancelled. Rerun T016.
- [x] T018 [US1] Add a `five-outcomes` scenario to `.claude/acceptance/tools/desktop_capture.mjs` and its scripted model; capture quickstart scenarios 2 and 3 in both languages, live and after reopening. (Captured; a reopened conversation shows no tool rows. Accepted as a known limit by the maintainer's ruling of 2026-12-08, see spec.md Clarifications.)

**Checkpoint**: `npm test -w @loopplane/desktop`, `npm run typecheck -w @loopplane/desktop`, T009 and T012 green.

## Phase 4: User Story 2 — Remove a bound folder (P1)

**Goal**: Remove on every folder row; after it, file tools are off and the next run starts clean.
**Independent test**: quickstart scenarios 4, 5 and 6.

- [x] T019 [P] [US2] Add failing tests in `apps/desktop/src/__tests__/sessions.test.tsx`: every folder row has a Remove control whose accessible name carries the folder's name; it sits in the same row as the relink control when that is shown; it is disabled while `busy`; choosing it calls `onRemove` with the folder id; with no folder left the list shows its empty text and the bind control is still there (FR-008, FR-013, spec Edge Cases).
- [x] T020 [P] [US2] Add a failing test in `tests/integration/test_desktop_sidecar.py`: `workspace.remove` sent while an interactive submit that uses that folder is in flight is answered with the busy error and the reference is still listed afterwards; after the submit ends the same request removes it. If the sidecar already behaves so, record that and change nothing for it (FR-013, research R4).
- [x] T021 [P] [US2] Add a failing test in `tests/unit/test_desktop_workspace.py`: after `remove`, every file of the bound folder has the same bytes and modification time as before, and the folder still exists (FR-009). If it passes at once, record that.
- [x] T022 [US2] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx`: removing the folder in use clears the selection, shows the no-folder line and the notice, and a later list refresh does not select another ready folder; the next submit sends no workspace id, makes exactly one run request and no retry; removing a folder not in use keeps the selection; selecting or binding a folder afterwards turns the automatic pick back on (FR-010 to FR-012, SC-004).
- [x] T023 [US2] Add the Remove control and the `onRemove` prop to `apps/desktop/src/components/SessionSidebar.tsx`. Rerun T019.
- [x] T024 [US2] In `apps/desktop/src/App.tsx`, add the remove handler (calls `removeWorkspace` from `apps/desktop/src/sidecar.ts`), the in-memory "do not pick another folder" flag used by `refreshLists`, and the notice; add the Remove label, its accessible name and the notice sentence in both languages to `apps/desktop/src/i18n.tsx`. Rerun T022.
- [x] T025 [US2] Add a `remove-folder` scenario to `.claude/acceptance/tools/desktop_capture.mjs` that records the folder's file list and hashes before and after, timestamps the click and the first frame that shows the no-folder line (within one second, SC-003), and repeats "remove the folder in use, then send a message" ten times, counting run requests and failed attempts (SC-004); capture quickstart scenarios 4, 5 and 6.

**Checkpoint**: desktop Vitest and typecheck green; T020 and T021 green.

## Phase 5: User Story 3 — See which folder is bound (P2)

**Goal**: a new folder is shown by its own name in the sidebar summary, the folder list and the conversation header.
**Independent test**: quickstart scenario 1.

- [x] T026 [P] [US3] Add failing tests in `apps/desktop/electron/__tests__/workspace-label.test.ts` (new) for a pure function `workspaceLabel(path, labelsInUse)`: the last part of a Windows path and of a POSIX path; a trailing separator; a drive root gives `D:`; a POSIX root gives `/`; a name in use gives ` (2)`, and ` (3)` when ` (2)` is in use too; the result never contains a path separator (FR-014, FR-015).
- [x] T027 [P] [US3] Add a failing test in `apps/desktop/electron/__tests__/workspace.test.ts`: the bind handler requests `workspace.list` and then `workspace.bind` with the computed label, and ignores a label sent by the renderer (FR-014).
- [x] T028 [US3] Create `apps/desktop/electron/workspace-label.ts` and use it in the bind handler of `apps/desktop/electron/ipc-handlers.ts`. Rerun T026 and T027.
- [x] T029 [US3] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx` and `apps/desktop/src/__tests__/sessions.test.tsx`: a reference labelled `notes-demo` shows that name in the three places in both languages; a reference labelled `Workspace` shows `Workspace` in English and `工作區` in Traditional Chinese; a long name is shortened on screen and its full text is available as the title and to assistive technology (FR-016, FR-017).
- [x] T030 [US3] Add `workspace.genericLabel` to `apps/desktop/src/i18n.tsx` and one helper that turns a stored label into the shown name; use it in `apps/desktop/src/App.tsx` and `apps/desktop/src/components/SessionSidebar.tsx`. Rerun T029.
- [x] T031 [US3] Add a `folder-names` scenario to `.claude/acceptance/tools/desktop_capture.mjs` (two folders with the same name from two places); capture quickstart scenario 1.

**Checkpoint**: desktop Vitest and typecheck green; `tests/unit/test_desktop_backup.py` and `tests/integration/test_desktop_restore.py` unchanged and green with a named folder in the profile.

## Phase 6: User Story 4 — Notice that a folder is gone (P2)

**Goal**: the sidebar shows a missing folder within ten seconds, or two seconds after the window returns to the front, with no message sent.
**Independent test**: quickstart scenario 7.

- [x] T032 [P] [US4] Add failing tests in `tests/unit/test_desktop_workspace.py` and `tests/integration/test_desktop_sidecar.py` for `workspace.probe` per `contracts/desktop-tools-polish.md`: one entry per reference in list order; `present` false after the folder is renamed and true after it is renamed back; false for a reference marked as needing relink and for a binding of another profile; the result carries no path and no label; the profile file and the private bindings file have the same bytes and modification time before and after; it answers while a submit, a backup and a restore reservation hold the lease; it needs no mutation id (FR-018 to FR-020, FR-024).
- [x] T033 [US4] Sidecar half. First read how `serve_rpc` in `apps/desktop/sidecar/bridge.py` admits requests while a submit is in flight and while backup or restore owns the lease, and how `workspace.list` is treated there. Then add `probe` to `apps/desktop/sidecar/workspace.py` (reads only; a file that is being replaced is read as the old or the new whole file, never as an error) and to `apps/desktop/sidecar/methods/workspace.py` (no lease, no mutation id); register `workspace.probe` in the method names of `apps/desktop/sidecar/bridge.py` and admit it in the predicate that lets a request through during a submit. If the bridge cannot answer a read during backup or restore without weakening a guarantee those flows rely on, stop and report: the contract's lease row is then corrected by the maintainer, not worked around. Update the method lists in `tests/integration/test_desktop_sidecar.py` and `tests/contract/test_desktop_rpc_v1.py`. Rerun T032 and `tests/contract/test_desktop_boundary.py`.
- [x] T043 [US4] Electron half: `workspace.probe` in `apps/desktop/electron/sidecar-rpc.ts` (required methods), `apps/desktop/electron/ipc-channels.ts`, `apps/desktop/electron/ipc-handlers.ts`, `apps/desktop/electron/preload.ts`, `apps/desktop/src/global.d.ts` and `apps/desktop/src/sidecar.ts`, with a failing test first in `apps/desktop/electron/__tests__/workspace.test.ts` and the lists in `apps/desktop/electron/__tests__/helpers.ts` and `apps/desktop/src/__tests__/sidecar-rpc.test.ts`. Add one row and the method name to `specs/078-desktop-cowork-parity/contracts/desktop-rpc-v1.md`.
- [x] T044 [US4] Review gate: `code-reviewer` and `architecture-reviewer` on the diff of T033 and T043 (a request added to an exposed interface; no lease by design; answered during a submit). Record dispositions; fix Important findings before T035.
- [x] T034 [US4] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx` with fake timers: the window probes every eight seconds while visible and once on focus or on becoming visible, and not while hidden; a `present: false` entry shows that folder as unavailable with no submit made; `present: true` restores the stored availability; a folder removed while a probe is in flight does not come back; several folders missing at once are all shown; when the folder in use is missing the composer line says it cannot be used (FR-018 to FR-020, spec Edge Cases).
- [x] T035 [US4] Add the probe schedule to `apps/desktop/src/App.tsx`. Rerun T034.
- [x] T036 [US4] Add a `folder-gone` scenario to `.claude/acceptance/tools/desktop_capture.mjs` that renames the folder on disk and timestamps the change and the first frame that shows it; run it ten times in the foreground and ten times with the window brought back to the front; capture quickstart scenario 7 (SC-006).

**Checkpoint**: the suites of T032 and T033 green; desktop Vitest, typecheck and build green.

## Phase 7: User Story 5 — Dialogs (P3)

**Goal**: one-choice questions, and focus that stays inside both dialogs.
**Independent test**: quickstart scenario 8.

- [x] T037 [US5] Add failing tests in `apps/desktop/src/__tests__/App.test.tsx`: a question with three options renders one-choice controls, choosing a second clears the first, and the hint says to choose one in both languages; a question with one option still uses a one-choice control; in the open question dialog and the open approval dialog, twenty Tab and twenty Shift+Tab presses keep focus inside; Escape and Stop run behave as before (FR-021, FR-022, SC-007).
- [x] T038 [US5] In `apps/desktop/src/App.tsx`, pass `multiple={false}` to the question dialog and `trapFocus` to both dialogs; add the hint in both languages to `apps/desktop/src/i18n.tsx` if the shared one does not say "choose one". Rerun T037.
- [x] T039 [US5] Add a `dialogs` scenario to `.claude/acceptance/tools/desktop_capture.mjs` that logs the focused control after each key press; capture quickstart scenario 8.

## Phase 8: Acceptance and close

- [x] T040 Run the planned final verification once on the finished tree: `npm run typecheck -w @loopplane/desktop`, `npm test -w @loopplane/desktop`, `npm test -w @loopplane/web`, `npm run build -w @loopplane/desktop`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run pytest` with a short `--basetemp`. Confirm `git diff --stat main -- apps/web src/loopplane packages/cowork-presentation/src/vocabulary.ts` is empty (FR-007, FR-025, SC-008).
- [x] T041 Have the captured evidence of every `live` gate judged against the spec and U1 to U4, then write the acceptance report as a page under `.claude/acceptance/` with, per state, before and after, the verdict per gate, the result per usability statement and the states nobody captured.
- [x] T042 Update `docs/loopplane-agent-board.md`, `CHANGELOG.md` under Unreleased and `docs/desktop-gui.md` (the Remove control, folder names, the availability check and the new request); write `specs/096-desktop-tools-polish/implementation-evidence.md`.

## Dependencies

- Phase 2 blocks Phase 3 (T006) and Phase 7 (T007, T008).
- Phases 3, 4, 5, 6 and 7 are independent in behaviour. They share `App.tsx` and `i18n.tsx`, so their wiring tasks (T017, T024, T030, T035, T038) run one at a time, in that order.
- T033 depends on T032. T043 depends on T033. T035 depends on T044.
- Phase 8 depends on every earlier phase.

## Parallel opportunities

- T003, T004 and T005 (three test files of the shared package).
- T010, T011 and T012 (three new test files), then T013 and T014 (two new modules).
- While Phase 3 or 4 holds `App.tsx`: T026 to T028 (Electron only) and T032 with the sidecar half of T033 (Python and the Electron bridge). T033 and T028 both edit `apps/desktop/electron/ipc-handlers.ts`, so those two do not overlap.
- T019, T020 and T021.

## Implementation strategy

MVP is Phase 2 plus Phase 3 (US1): the rows that every run with tools shows.
Then US2, which gives back control over granted access. US3 and US4 follow, and
US5 last. Each phase ends with its own live capture, so a phase can be shown
to the maintainer on its own.
