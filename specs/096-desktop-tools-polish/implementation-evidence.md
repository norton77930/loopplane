# Implementation Evidence: Desktop Workspace Tools Polish

**Date**: 2026-12-08
**Branch**: `096-desktop-tools-polish` (parent `main` at `0c52fcc`)
**Status**: Verified 2026-12-09 on the maintainer's approval. Merged into `main` with pull request #19 (merge commit `3ee8bcf`, 2026-12-08).

## Behavior in this tree

- Every finished tool row in the desktop window reads one of five outcomes (Completed, Refused by you, Refused: outside the folder, Failed, Cancelled) in English and Traditional Chinese. The outcome is decided from the recorded reason text.
- In Traditional Chinese the window translates the runtime's reasons and keeps paths, tool names and numbers as written. A refused, failed or cancelled row shows the sentence once, as the reason line, in both languages; a completed row keeps its result.
- Each folder row in the sidebar has a Remove control, disabled while a run is in progress. Removing a folder changes no file. When the removed folder was in use, file tools turn off until a folder is selected or bound.
- A new folder is named after the last part of its path, numbered when the name is in use. The Electron main process computes the name; the path does not reach the window.
- The window polls the new read-only request `workspace.probe` every eight seconds while visible and once when it returns to the front, and shows a folder that is gone as missing without a message. The request takes no lease, writes nothing and returns an id and a present flag per folder.
- The question dialog takes one answer. Tab and Shift+Tab stay inside the question and approval dialogs.
- The shared presentation package gained optional props only. `apps/web`, `src/loopplane` and the shared vocabulary have no diff against `main`.

## Commits

| Commit | Subject |
|--------|---------|
| `c847282` | docs: specify 096 desktop workspace tools polish |
| `5088796` | docs: plan 096 desktop workspace tools polish |
| `e88df3b` | docs: record the R5 ruling and the tasks for 096 |
| `cdbc14f` | docs: apply the analyze findings to the 096 tasks |
| `5b2acea` | feat: optional host hooks in the shared tool row and dialogs (096) |
| `7097d5b` | feat: read-only workspace.probe in the desktop sidecar (096) |
| `9884e14` | feat: workspace.probe through Electron and folder names from the path (096) |
| `aec8461` | feat: five outcome words and translated reasons in the desktop window (096) |
| `c7b8ec4` | feat: remove a bound folder and show the generic folder name (096) |
| `cdaf600` | feat: folder availability polling and one-answer dialogs in the desktop window (096) |
| `34a6f0f` | fix: workspace.probe no longer stalls a run, and folder names stay distinct (096) |
| `dda9fcb` | fix: refusal reason as the desktop rules write it, shown once per row (096) |

The commit that adds this file also replaces user-path fixtures in three desktop test files with neutral paths, which the public-safety scan requires.

## After the first push

Two commits followed CI findings on the pull request:

- `bb7611f`: the gate "Verified specs untouched" failed because the branch had added `workspace.probe` to two contract files of unit 078, which is Verified. Both files were restored; the 096 contract is the record of the request.
- `35fe87d`: `test_a_check_past_its_deadline_is_absent_and_is_not_started_again` failed once on Ubuntu. The test assumed that the probe which reports a folder present had started a new directory test; when the released test returns while that probe waits for the other folder, its answer is reported instead. The behaviour is as intended and only the test changed. With the test's return delayed 15 ms the old assertion failed 12 of 15 runs and the new one 0 of 25.

On `35fe87d` every CI run passed on Ubuntu and Windows (CI, desktop, web).

## Machine evidence

Final verification, 2026-12-08:

| Check | Result |
|-------|--------|
| `uv run pytest` (full suite) | 2964 passed, 75 skipped |
| `uv run ruff check .`, `uv run ruff format --check .` | clean (620 files) |
| `uv run mypy` | no issues in 231 source files |
| Shared package Vitest | 179 passed |
| `npm test -w @loopplane/web` | 314 passed |
| `npm test -w @loopplane/desktop` | 538 passed |
| Typecheck, web and desktop | clean |
| `npm run build -w @loopplane/desktop` | built |
| `git diff --stat main -- apps/web src/loopplane packages/cowork-presentation/src/vocabulary.ts` | empty |

The first full run, on commit `dda9fcb`, had one failure: `tests/contract/test_public_safety.py` flagged absolute user paths used as fixtures in three desktop test files. They were replaced with neutral paths and the suite was run again.

## Review evidence

`workspace.probe` adds one request to the desktop request interface, so it had a code review and an architecture review.

- Architecture review, round 1: no Important finding.
- Code review, round 1: three Important findings, all fixed in `34a6f0f`. A disk check that did not return blocked the sidecar loop and a running turn; a probe read just before its submit started waited for the whole turn; a folder name with trailing whitespace escaped the numbering.
- Code review and architecture review of the fix: no Important finding.

Follow-ups from the reviews, not fixed here: the route for a probe read before its submit starts is keyed on the method name and not on the set of requests admitted beside a submit; the reason for hand-managed daemon threads instead of `anyio.to_thread` is not written in the code; the cap on overdue checks is per store instance; reading the two profile files can block the loop for up to 0.62 s when Windows denies a read; no test pins that both files are read before the first await.

## Live evidence

Captured on the unpackaged app with the real sidecar and a scripted model, in English and Traditional Chinese, and judged by a separate verifier. Round 1 found two defects (fixed in `dda9fcb`) and three gaps in the evidence; round 2 is the result below.

| Scenario | Result |
|----------|--------|
| 1 Folder name | Pass |
| 2 Outcome words | Pass for the live words in both languages. The words after reopening are a known limit (see "Open") |
| 3 Reasons | Pass |
| 4 Remove | Pass. Click to the no-folder line 49.5 to 615.1 ms over 20 trials (limit 1 s); file hashes identical 20 of 20; the next message got one reply with no tool offered, 20 of 20 |
| 5 Remove the folder not in use | Pass |
| 6 Remove during a run | Pass |
| 7 Folder gone | Pass. Foreground 4.3 to 7.6 s (limit 10 s), bounded by the 8 s poll; after the window returns 113 to 251 ms (limit 2 s) |
| 8 Dialogs | Pass. Focus left the dialog on 0 of 40 key presses; on the 095 code it left on 28 and 29 of 40 |

Compared with a capture of the 095 code: Escape and Stop run act as before in both dialogs. Only the row words changed.

## Open

- **Reopening, accepted as a known limit (maintainer's ruling, 2026-12-08).** FR-003, FR-004 and SC-001 ask for the same word after a conversation is reopened. The desktop window does not load a past conversation, and `session.history` returns role and text only, so no reopened row exists to observe. The rule that decides the word from a record is covered by unit tests in `apps/desktop/src/__tests__/toolOutcome.test.ts` and `App.test.tsx`. Loading past conversations is left to a later unit.
- Escape on the question dialog closes it and leaves the run waiting with no way to answer. The 095 code does the same.
- `workspace.remove` sent while a run is in progress is not refused by the sidecar; it waits and then removes. The disabled control is the only guard.
- Six runtime reason forms have no translation and show in English.
- The 078 request contract is closed because 078 is Verified, so its method list and its "all five `workspace.*` methods" line do not mention `workspace.probe`. The 096 contract is the record of the new request.
