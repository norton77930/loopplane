# Research: Desktop Workspace Tools Polish

Findings come from reading the code on 2026-12-08. Each decision names the
requirement it serves.

## R1. Where the five outcome words are decided (FR-001 to FR-004, FR-007)

**Finding**: the row label is built in the shared package
(`packages/cowork-presentation/src/components/MessageList.tsx`, `toolRowState`)
from four states: `success`, `failure`, `denied`, `outOfScope`. The words live
in the shared `vocabulary.ts` and the web app's tests expect them. There is no
cancelled state. `denied` is set only in renderer memory when the person
clicks Deny, so a reopened conversation shows the same step as `failure`.

**Decision**: the shared `MessageList` gains one optional prop,
`describeToolRow`, that returns the label and the reason text for a tool
record. When the prop is absent the component behaves as today. The desktop
supplies it from a new module `apps/desktop/src/toolOutcome.ts`, which maps a
record to one of five outcomes from recorded data only:

| Outcome | Rule, in this order |
|---|---|
| Cancelled | reason is `reviewer disconnected`, or the question reason `the question was not answered (no user attached or cancelled)`; or the step has no result and the run was cancelled in this window |
| Refused by you | reason is `denied by reviewer` |
| Refused: outside the folder | the existing scope-refusal test (`isScopeRefusal`) |
| Completed | outcome `success` |
| Failed | every other finished step |

The in-memory `denied` flag and a live cancel agree with the rules above, so
the live word and the reopened word are the same for every step whose result
was recorded.

**Rationale**: the persisted record carries the runtime's reason text and no
other trace of a denial or a cancel. Matching that text is the only way to get
the same word after reopening without a new field, which FR-024 forbids.

**Alternatives considered**: changing the shared vocabulary (changes the web
app, against FR-007); recording a denial flag in the checkpoint (against
FR-024); keeping the flag in renderer storage (lost on another device and
after restore).

## R2. Translating reasons (FR-005, FR-006)

**Finding**: the reasons are English sentences written by the runtime. Six are
fixed; the others carry a path, a tool name or a number of seconds. The
desktop has no reason translation today.

| Reason in the spec | Runtime text | Variable part |
|---|---|---|
| outside the bound folder | `path resolves outside the working scope` | none |
| no folder bound | `This tool needs a workspace folder bound to the conversation.` | none |
| refused by the person | `denied by reviewer` | none |
| cancelled while waiting | `reviewer disconnected` | none |
| tool not available | `{tool} is not available for autonomous use`; `unknown tool: {name}` | tool name |
| file not found | `cannot read {path}: no such file or directory` and the write and edit forms | path |
| file is not text | `This file is not text (not valid UTF-8), so it was not read.` | none |
| changed since read | `stale write rejected: {path} changed since it was last read in this session`; the same with `stale edit` | path |
| time limit exceeded | `{tool} exceeded its {N}s execution time limit` | tool, seconds |
| cut off and repaired | `interrupted before completion; repaired on resume` | none |
| no person available | `no user is available to answer questions`; `no reviewer available` | none |
| question not answered | `the question was not answered (no user attached or cancelled)` | none |

**Decision**: a new module `apps/desktop/src/reasons.ts` holds an ordered list
of matchers (exact text or an anchored pattern with named captures) and a
Traditional Chinese template per matcher. Captured parts are inserted
unchanged. A reason no matcher accepts is returned as written. In the English
window reasons are shown as written.

A fixture, `apps/desktop/src/__tests__/fixtures/runtime-reasons.json`, lists
one sample per matcher. A Vitest test checks that every sample is translated
and keeps its path. A pytest test builds each sample from the runtime's own
constants and functions and compares it with the fixture, so a reworded
runtime reason turns a test red.

**Rationale**: the window owns the translation (Clarifications), and the
fixture is the only link between two languages that cannot import each other.

**Alternatives considered**: message keys sent by the runtime (changes the
runtime's words, against FR-007 and FR-024); translating in the shared
package (changes the web app).

## R3. Folder names (FR-014 to FR-017)

**Finding**: the label is stored in the portable profile as one of exactly
four keys of a folder reference (`id`, `label`, `availability`, `actions`).
Two validators reject any other key. The Electron main process has the chosen
path and sends the label `Workspace`; `workspace.bind` already accepts a
`label`.

**Decision**: the main process computes the label in the bind handler: the
last part of the chosen path, or the drive (for example `D:`) for a drive
root. It reads `workspace.list` first and adds ` (2)`, ` (3)` and so on until
the label is not in use. It sends the label through the existing `label`
parameter. The sidecar's own default stays `Workspace`. A stored label equal
to `Workspace` is shown with the key `workspace.genericLabel` (`Workspace` or
`工作區`). Relinking keeps the stored label.

**Known limit**: a folder really named `Workspace` is shown as `工作區` in the
Traditional Chinese window, because nothing stored tells it from the old
generic label.

**Rationale**: no new field, no new request and no change to a sidecar
default. The path never reaches the window.

**Alternatives considered**: naming in the sidecar (changes a default value
there); a `name` field (rejected by the two validators and against FR-024).

## R4. Removing a folder (FR-008 to FR-013)

**Finding**: `workspace.remove` exists and is wired through the main process,
the preload bridge and `sidecar.ts`. No component calls it. Today the selected
folder id lives only in `App.tsx` state and is not cleared when the folder
goes, so the next run sends a stale id, fails in the sidecar and is retried
without a folder. `refreshLists` picks the first ready folder whenever nothing
is selected.

**Decision**: `SessionSidebar` gains an `onRemove` prop and a Remove button on
every folder row, disabled while `busy`. The handler in `App.tsx` calls
`removeWorkspace`, then, if the folder was selected, clears the selection and
sets a flag that stops `refreshLists` from picking another folder until the
person selects or binds one. It shows a notice with the agreed sentence. The
flag is in memory, so a restart picks the first ready folder as today.

**Open point for the tasks step**: the 078 presentation contract sketches
`remove(workspaceId, confirmation)`. The shipped bridge takes only the id, and
096 assumes no confirmation dialog. The plan follows the shipped bridge and
the 096 assumption.

**To verify in the slice**: what the sidecar answers when a folder is removed
while a run that uses it holds the lease. The window disables the control; a
test pins the sidecar's answer.

## R5. Availability without a message (FR-018 to FR-020) — ruled: option B

**Finding**: nothing in the desktop checks the disk except
`workspace.revalidate`, and nothing polls or listens for window focus.
`workspace.revalidate` is a mutation by contract (078, profile contract): it
takes the profile mutation lease and, on success, rewrites the private
bindings file and the portable profile. When the folder is missing it answers
not-found and stores nothing; the window keeps a "missing" state of its own.
While a run, a backup or a restore holds the lease it answers busy.

FR-024 says this feature reuses the existing requests and adds none.

**Option A, stays inside FR-024**: the window calls `workspace.revalidate` for
every folder every eight seconds while it is visible and idle, and once when
it regains focus.

- Two atomic file replacements per folder per check, all day.
- No check while a run is in progress, so FR-018 is not met during a run. The
  run itself reports the missing folder, as today.
- Each check takes the lease, so it can make a person's own action answer
  busy for a moment.
- A failed file replacement would show a healthy folder as unavailable.

**Option B, needs FR-024 reworded**: add one read-only request,
`workspace.probe`, that reads the bindings and tests the paths without taking
the lease and without writing. The window polls it on the same schedule.

- Meets FR-018 at all times, with no writes.
- One new method in the pinned method lists (the sidecar registry, the
  Electron required list and the tests that pin both) and one additive row in
  the 078 request contract. That is a change to an exposed interface, so it
  gets an architecture review.

**Recommendation**: option B. A read should not be a write, and option A
turns a check that happens a few times a session into thousands of profile
rewrites a day.

**Decision**: option B, by the owner's ruling of 2026-12-08. FR-024 was
reworded to allow this one request.

Shape of the request:

- name `workspace.probe`, parameters `{}`, no mutation id;
- result `{ "workspaces": [ { "id", "present" } ] }`, one entry per folder reference, `present` true when the bound path is a directory now;
- a folder whose stored availability is `relink_required`, or whose binding is missing or stale, is reported `present: false`;
- it takes no lease, writes nothing and returns no path or label;
- it answers beside a running submit (it is in the bridge's set of requests admitted during a submit) and during a restore reservation;
- found while building it: while `backup.create` or `restore.commit` runs it waits for that request to return, as `workspace.list` does. A backup runs without yielding, and a restore commit switches the profile generation, so answering beside either was not attempted. A folder that disappears during one of them is shown a few seconds late.

The window polls it every eight seconds while visible and once when it
regains focus, and maps `present: false` to its existing "missing" state and
`present: true` back to the stored availability. `workspace.revalidate` keeps
its role before a run.

## R6. Dialogs (FR-021, FR-022)

**Finding**: `QuestionDialog` defaults to several answers and the desktop does
not say otherwise; the web app's tests expect checkboxes. A focus trap hook is
exported by the shared package, but its Escape handling calls `onClose` and it
focuses the first control, while the approval dialog must treat Escape as deny
and start on Deny.

**Decision**: the desktop passes `multiple={false}`. The shared hook gains
options to leave Escape and the first focus to its caller; its defaults are
unchanged. Each dialog gains an opt-in `trapFocus` prop that the desktop sets.
The web app passes neither and is unchanged.

## R7. Checks that already exist

- Desktop: `npm run typecheck -w @loopplane/desktop`, `npm test -w @loopplane/desktop`, `npm run build -w @loopplane/desktop`.
- Shared package and web tests are the pin for "the web app is unchanged".
- Python: the desktop unit, integration and contract suites under `tests/`.
- The packaged smoke finds controls by fixed English names; new strings must not rename them.
- Live states: capture scenarios on the unpackaged app, as in 095.
