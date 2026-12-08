# Data Model: Desktop Workspace Tools Polish

Nothing stored changes shape. This file names what the window derives.

## Folder reference (stored, unchanged shape)

| Field | Meaning | Change in 096 |
|---|---|---|
| `id` | opaque id | none |
| `label` | name shown for the folder | new folders get the folder's own name, made distinct; old folders keep `Workspace` |
| `availability` | `available`, `unavailable`, `relink_required` | none |
| `actions` | actions offered | none |

Rules for a new label:

- the last part of the chosen path; for a drive root, the drive, for example `D:`;
- if a bound folder already has that label, add ` (2)`, then ` (3)`, until it is not in use;
- the label is never a path.

Display rule: a label equal to `Workspace` is shown in the window's language.

## Tool step outcome (derived in the window, never stored)

One of `completed`, `refusedByYou`, `refusedOutside`, `failed`, `cancelled`.
Derived from the tool record: its outcome, its error category and reason, and,
for a step with no result, whether the run was cancelled in this window. Rules
are in [research.md](research.md) R1.

State changes of one row:

- running → completed, refusedByYou, refusedOutside or failed when its result arrives;
- running → cancelled when the run is cancelled before a result arrives;
- cancelled with no recorded result → failed after the conversation is reopened, with the repair reason (spec, Edge Cases).

## Known reason (window only)

| Field | Meaning |
|---|---|
| matcher | the exact runtime text, or an anchored pattern with named parts |
| parts | `path`, `tool`, `name`, `seconds`: copied into the translation unchanged |
| template | the Traditional Chinese sentence |

A reason with no matcher is shown as written.

## Window state added

| State | Where | Lifetime |
|---|---|---|
| folder shown as missing | renderer memory, as today | until the next check says otherwise |
| "do not pick another folder" flag | renderer memory | from removing the folder in use until the person selects or binds a folder, or the app restarts |
