# Implementation Evidence: Desktop Workspace Tools and In-Run Answers

**Date**: 2026-12-05
**Branch**: `095-desktop-workspace-tools` (parent `ca2e5ff`, the merge of PR #11)
**Status**: Implemented. Not Verified. Local branch, not pushed.

## Behavior in this tree

- `RuntimeConfig.workspace_tools` defaults to `None`. When set, the host registers `read_file`, `glob_files`, `search_files`, `grep`, `write_file`, `edit_file` and `ask_user`, marked workspace-bound-only, and installs fixed permission rules: `write_file` and `edit_file` ask every time, the rest are allowed. `run_command` is not registered.
- A run is offered those tools only when its session was opened with `workspace_bound=True`. The desktop passes it from whether a workspace folder was resolved, at open and at every resume. The gateway leaves the tools out of an unbound run's listing and denies a call that arrives anyway.
- The desktop sidecar answers `interaction.answerApproval` and `interaction.answerQuestion` while a submit is in flight, under the lease that submit holds, for the owning pane and the pending request only. Cancel, pane release, stdin end and `system.shutdown` end a run that waits on a dialog.
- The renderer shows one line above the composer when no folder is bound, names the folder and offers Relink when it cannot be used, opens the approval dialog with focus on Deny, and offers Stop run inside the dialogs.
- A workspace may not be the profile folder, contain it, or lie inside it.

## Commits

095 commits on the branch (`e25b8c1` and `57a7248` are earlier desktop fixes, not part of this unit):

| Commit | Subject |
|--------|---------|
| `a085421` | docs(095): specify desktop workspace tools and in-run answers |
| `59d5280` | docs(095): accept ADR 0023 and record the picked no-folder mockup |
| `1e3920c` | docs(095): plan desktop workspace tools and amend ADR 0023 |
| `f7ee35c` | docs(095): add tasks and resolve the analysis findings |
| `4e3745f` | feat(gateway): offer workspace-bound tools only to bound runs (095 phase 2) |
| `3b02151` | feat(host): add opt-in workspace tools with fixed approval rules (095 phase 3) |
| `d405c74` | feat(desktop): bind workspace tools to the session's folder (095 phase 4) |
| `39f50f0` | feat(desktop): refuse a workspace that overlaps the profile folder (095) |
| `870f974` | fix(desktop): retry a briefly denied atomic save on Windows (095) |
| `edfc021` | feat(desktop): answer approvals and questions during a run (095) |
| `78f5870` | feat(desktop): open the approval dialog with focus on Deny (095) |
| `3a3b3bd` | fix(desktop): end the run and finish teardown when the app quits (095) |
| `0a8cc4d` | fix(desktop): stop the quit from waiting forever on the MCP flush (095) |
| `cf05b1f` | feat(desktop): explain above the composer why file tools are off (095) |
| `f686a0e` | fix(desktop): keep replying and name the folder when it is gone (095) |
| `bdd1228` | fix(desktop): end the run when its pane closes with a dialog pending (095) |
| `03f1954` | feat(desktop): stop a run from inside an open dialog (095) |
| `4e9d4a9` | test(desktop): run the workspace-tool guarantees twenty times each (095) |

## Machine evidence

- `apps/desktop` Vitest: **381 passed**. `tsc --noEmit`: OK.
- `packages/cowork-presentation` Vitest: **157 passed**. `tsc`: OK.
- `tests/integration/test_desktop_sidecar.py`: **53 passed**, including the T043 tests of 20 trials each for SC-002, SC-003, SC-004 and SC-005. SC-005 (the next submit completes within two seconds after a cancel with an approval pending) failed 4 of 14 runs while other captures and test runs loaded the machine, and passed 5 of 5 alone on an idle machine. It is classified as load, not a regression; the timing is sensitive to machine load (see follow-ups).
- Contract audits (`tests/contract/test_public_safety.py`, `tests/contract/test_spec_task_audit.py`): **16 passed**.
- This note records no whole-suite pytest run. Do not treat an earlier suite figure as coverage for the final tree.

## Review

- `code-reviewer` passed the sidecar answer routing (`bdd1228`) after one fix round. Finding I1: a release frame read before its submit was dequeued could hang, because the stop frame was matched against a submit that was not yet running. Fixed by deciding the routing of stop frames at read time. The second round found no Important finding.
- The gateway seam (`4e3745f`), the host entry point (`3b02151`), the sidecar binding (`d405c74`), the workspace overlap rule (`39f50f0`), the atomic save (`870f974`), the answer admission (`edfc021`) and the quit and teardown fixes (`3a3b3bd`, `0a8cc4d`) each carry a review in their `Verified:` trailer. This note does not restate their findings.

## Live acceptance

Captured on the final tree (head `4e9d4a9`) on 2026-12-05, 04:29 to 04:37 UTC: 14 launches of the unpackaged app with a real sidecar and a scripted model, all exiting 0. An `acceptance-verifier` judged the captures and gave **PASS on all 16 capture gates**:

- visual, against the picked mockups: the no-folder line unbound and bound, in English with the light theme and in zh-TW with the dark theme;
- live: approve in English and zh-TW, read, outside the folder, deny, two writes, question in English and zh-TW, cancel through Stop run, ten writes in one launch, folder gone, quit with a dialog open followed by a reopen.

Screenshots are kept with the maintainer's acceptance records and are not committed.

## Not captured

- The packaged build.
- A folder removed during a run; it was removed between runs.

## Real provider

Quickstart scenario 10 passed on 2026-12-05 on `main` (`7ddd3e1`) with an Anthropic Claude model. With a folder bound, `read_file` succeeded and the reply quoted the file. The folder was then removed through the desktop's own workspace API, because the UI has no unbind control. A plain message after that got a normal reply, and the run ended with natural completion.

## Known follow-ups, not blocking

- The UI has no control to unbind a folder; `workspace.remove` is not reachable from any screen.

- The bound folder is shown by the generic label "Workspace", not by its name.
- Step labels read "success", "Denied by you" and "Outside the folder", not the spec's wording; a cancelled write's row reads "failure".
- Some result text stays English in zh-TW.
- The question dialog uses checkboxes for single-pick prompts.
- After a folder is removed, the sidebar says Ready until the next tool attempt.
- The English no-folder wording is not yet confirmed by the owner.
- Two submits queued for one subscription bind stop frames to the oldest; the renderer never sends two.
- A release beside the lane can overlap shutdown teardown (pre-existing).
- T039 covers a clean quit only; a killed process is not covered.
- The SC-005 timing is sensitive to machine load.
- A quit during any active run waits at most two seconds for the MCP flush, so a refresh token rotated during that run may not be saved.

## Task state

T044 (planned final verification), T046 (acceptance report page) and the unticked capture tasks in `tasks.md` are not claimed by this note. T047 is this documentation. The unit stays Implemented; Verified needs the owner's decision after merge.
