# Contract: Desktop Workspace Tools Polish

## What does not change

- Event format, checkpoint fields, tool result fields.
- Every existing desktop request: name, parameters, result and lease rule.
- The words and reasons the runtime, the gateway and the sidecar send.
- The shape of a folder reference: `id`, `label`, `availability`, `actions`.
- The shared vocabulary of `packages/cowork-presentation` and what the web app and the command line show.
- The fixed English control names the packaged smoke looks for.

## Desktop requests used

| Request | Use in 096 | Change |
|---|---|---|
| `workspace.list` | read labels before naming a new folder; refresh the list | none |
| `workspace.bind` | sends the computed `label` | none: the parameter exists |
| `workspace.remove` | called by the new Remove control | none |
| `workspace.revalidate` | as today | none |
| `workspace.probe` | polled for availability | new, read-only (see below) |

### `workspace.probe` (new)

| | |
|---|---|
| Parameters | `{}`. No mutation id. |
| Result | `{ "workspaces": [ { "id": string, "present": boolean } ] }`, one entry per folder reference, in list order. |
| `present` | true when the reference is not `relink_required`, its binding belongs to this profile and its path is a directory at the time of the call. |
| Time limit | The disk check of each folder runs off the request loop with a limit of one second. A folder whose check has not returned by then is reported `present: false`; the next call tests it again once that check has returned. While sixteen or more checks are past the limit and still running, no new check starts, and a folder with no check running is reported `present: false` without being tested. |
| Known limit | `present` does not include the use-time check that a folder overlaps the profile directory. Such a folder reads `present: true` until `workspace.revalidate` marks it `relink_required` before a run. |
| Lease | none taken and none required. It answers beside a running submit, also when it is read just before that submit starts, and while a restore reservation holds the lease. |
| When it waits | While `backup.create` or `restore.commit` is running it is answered when that request returns, like `workspace.list`. A backup runs without yielding, so no request is read during it; during a restore commit the profile generation is being switched, and a read beside it could see half of each. |
| Writes | none: neither the profile nor the private bindings. |
| Privacy | no path, no label. |
| Errors | only the general ones every request has. A folder that is gone or is no longer a directory is `present: false`, not an error. A directory that exists but whose contents cannot be listed still reads `present: true`. |
| Protocol | The exact match of the method set at initialize is the compatibility gate; the protocol minor stays 0, as for the methods added after 078. |

It is added to every list in the code and tests that pins the desktop method
names. The 078 request contract is closed (078 is Verified) and is not edited:
this table is the record of the request, and it adds to the 078 method set.

## Shared package: additive, opt-in surface

Each item is optional. A host that passes none gets today's behaviour.

| Item | Contract |
|---|---|
| `MessageList` prop `describeToolRow(tool)` | returns `{ label, reason?, result? }` for a tool record; `result: null` hides the row's recorded result section, a string replaces the recorded result, an absent `result` keeps today's; when the prop is absent, the label and reason come from the shared vocabulary as today |
| `useFocusTrap` options | the caller may keep its own Escape handling and its own first focus; defaults are today's |
| `ApprovalDialog` and `QuestionDialog` prop `trapFocus` | when true, Tab and Shift+Tab wrap inside the dialog; Escape and Stop run behave as today |
| `QuestionDialog` prop `multiple` | exists; the desktop passes `false` |

## Window wording

Outcome words (keys in the desktop dictionary):

| Outcome | English | Traditional Chinese |
|---|---|---|
| completed | Completed | 已完成 |
| refusedByYou | Refused by you | 你已拒絕 |
| refusedOutside | Refused: outside the folder | 已拒絕：超出資料夾範圍 |
| failed | Failed | 失敗 |
| cancelled | Cancelled | 已取消 |

Kept: `File tools are off. Bind a folder so I can read and change the files in it.`

New strings (wording settled in the tasks step, in both languages): the Remove
control and its accessible name with the folder's name; the notice that the
folder was removed from LoopPlane and its files were not changed; the generic
label; the hint that says to choose one.

## Reason translation

- Input: the reason text of a refused or failed step.
- Output in Traditional Chinese: the translation when a matcher accepts the text, with every captured path, tool name and number unchanged; otherwise the input.
- Output in English: the input.
- The list of matchers covers at least the twelve reasons of FR-005; the samples are in `apps/desktop/src/__tests__/fixtures/runtime-reasons.json` and are checked against the runtime by a Python test.
