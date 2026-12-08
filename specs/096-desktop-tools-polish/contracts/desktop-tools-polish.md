# Contract: Desktop Workspace Tools Polish

## What does not change

- Event format, checkpoint fields, tool result fields.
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
| availability check | see research R5 | undecided: none (option A) or one read-only request added (option B) |

## Shared package: additive, opt-in surface

Each item is optional. A host that passes none gets today's behaviour.

| Item | Contract |
|---|---|
| `MessageList` prop `describeToolRow(tool)` | returns `{ label, reason? }` for a tool record; when absent, the label and reason come from the shared vocabulary as today |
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
