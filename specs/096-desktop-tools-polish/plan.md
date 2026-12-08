# Implementation Plan: Desktop Workspace Tools Polish

**Branch**: `096-desktop-tools-polish` | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/096-desktop-tools-polish/spec.md`

## Summary

Close the usability gaps left after unit 095, in the desktop app only. The
window derives one of five outcome words for every tool step from the recorded
result, and translates the runtime reasons it knows into Traditional Chinese.
A new folder is named after itself. The sidebar gets a Remove control that
uses the existing remove request and leaves file tools off afterwards. The
question dialog takes one answer, and both dialogs keep keyboard focus inside.
The shared presentation package gains optional props that the web app does not
pass. The window learns that a folder is gone by polling one new read-only
request, `workspace.probe`, which the owner allowed on 2026-12-08 by rewording
FR-024 ([research.md](research.md) R5).

## Technical Context

**Language/Version**: TypeScript (Electron main and React renderer); Python 3.12 for the sidecar's one new read-only request and one drift test
**Primary Dependencies**: none added
**Storage**: none changed. A folder's name goes in the existing `label` of its reference.
**Testing**: Vitest for the renderer, the Electron handlers and the shared package; the web app's tests as the pin for "web unchanged"; pytest for the reason drift check and the desktop suites; capture scenarios on the unpackaged app for live states
**Target Platform**: the desktop app (Windows first)
**Project Type**: desktop renderer and Electron main, plus opt-in props in a shared UI package
**Performance Goals**: removal shown within one second; a missing folder shown within ten seconds, or two seconds after the window returns to the front
**Constraints**: no change to the event format, checkpoint fields, runtime wording, the shape of a folder reference or any existing desktop request; exactly one desktop request added, read-only; no new dependency; the web app and the command line show what they show today; the fixed control names of the packaged smoke stay
**Scale/Scope**: one sidecar method with its bridge entries, two new renderer modules, one changed Electron handler, about twenty dictionary strings per language, four optional props in the shared package, one fixture and two tests that guard it

## Constitution Check

Pre-research: one item was held for the owner (R5) and ruled on 2026-12-08. PASS.

- I: the owner wrote the gaps, settled the open choices on 2026-12-05 and the spec is committed.
- II/IX: built on the repository's own components. No private reference material.
- III: no loop automation.
- IV: the window decides how to show a recorded result. It decides nothing about tools.
- V: no tool is resolved, authorized or executed outside the gateway. Removal and naming go through existing requests.
- VI: no event is added or changed. The outcome word is derived on the consumer's side of the bus.
- VII: a folder's name is not a path. New strings name no private place.
- VIII: no dependency.
- X: each slice starts with a failing test; rollback is in [quickstart.md](quickstart.md).

Stop-and-ask items of `AGENTS.md`:

- Default value: the sidecar's default label is not changed. The Electron handler sends a computed label in place of its own literal; the spec asks for this (FR-014).
- Outward web contract: unchanged. Shared components change only through optional props.
- Desktop request list: one read-only request added, `workspace.probe`, approved by the owner on 2026-12-08. No existing request changes.

## Project Structure

### Documentation (this feature)

`spec.md`, `checklists/requirements.md`, `plan.md`, `research.md`,
`data-model.md`, `contracts/desktop-tools-polish.md`, `quickstart.md`.
`tasks.md` comes from the tasks step.

### Source Code (repository root)

Shared package (`packages/cowork-presentation/src`):

- `components/MessageList.tsx`: optional `describeToolRow`.
- `hooks/useFocusTrap.ts`: options for Escape and first focus.
- `components/ApprovalDialog.tsx`, `components/QuestionDialog.tsx`: optional `trapFocus`.
- `vocabulary.ts`: not changed.

Desktop renderer (`apps/desktop/src`):

- `toolOutcome.ts` (new): the five outcomes from a tool record.
- `reasons.ts` (new): matchers and Traditional Chinese templates.
- `i18n.tsx`: outcome words, Remove, the notice, the generic label, the hint.
- `components/SessionSidebar.tsx`: Remove on every row; the folder's name.
- `App.tsx`: passes `describeToolRow`, `multiple={false}` and `trapFocus`; the remove handler and the "do not pick another folder" flag; no stale folder id on the next run; the availability schedule.

Electron main (`apps/desktop/electron`):

- `ipc-handlers.ts`: the bind handler computes a distinct label from the chosen path.

Sidecar and request lists (`workspace.probe`):

- `apps/desktop/sidecar/workspace.py`: a read-only `probe` on the store.
- `apps/desktop/sidecar/methods/workspace.py`: the method, with no lease and no mutation id.
- `apps/desktop/sidecar/bridge.py`: the method name list, and the rule that lets a read-only request through while a submit, a backup or a restore runs.
- `apps/desktop/electron/`: the required-method list, the channel, the handler, the preload entry; `apps/desktop/src/global.d.ts` and `sidecar.ts`.
- `specs/078-desktop-cowork-parity/contracts/desktop-rpc-v1.md`: one additive row and the method name in the listed set.

Tests:

- `packages/cowork-presentation/src/__tests__/`: the optional props, and that leaving them out changes nothing.
- `apps/desktop/src/__tests__/`: `toolOutcome`, `reasons`, sidebar removal, the App flows, dictionary completeness; fixture `fixtures/runtime-reasons.json`.
- `apps/desktop/electron/__tests__/`: label from path, drive root, collision.
- `tests/contract/test_desktop_reason_fixture.py` (new): every fixture sample equals what the runtime produces.
- `apps/web` tests: unchanged and green.

**Structure Decision**: the mapping and the translations live in the desktop
app because the spec limits the change to the desktop window. The shared
package only learns to ask its host. The label is computed in the Electron
main process because it is the one place that has both the path and the
request to bind.

## Slices and order

1. **Shared seams**: the four optional props, with tests that the default is unchanged. Evidence: machine (shared and web tests).
2. **Outcome words and reasons**: `toolOutcome.ts`, `reasons.ts`, the fixture and its two tests, dictionary strings, wiring in `App.tsx`. Depends on 1. Evidence: machine, then live (U3).
3. **Folder names**: the bind handler, the generic label, the three places. Evidence: machine, then live (U1).
4. **Remove**: the sidebar control, the handler, the flag, the notice, the first run without tools; pin the sidecar's answer to a removal during a run. Evidence: machine, then live (U2), and the files read back unchanged.
5. **Availability**: `workspace.probe` in the sidecar and through the bridge, every pinned method list, the 078 contract row, then the polling and focus schedule in `App.tsx`. Evidence: machine (the request answers while the lease is held, and the profile and bindings files are byte-identical before and after), then live (U4). This slice adds to an exposed interface, so it gets a code review and an architecture review. The sidecar half touches no file of slices 2 to 4 and can be built alongside them; the `App.tsx` half takes its turn.
6. **Dialogs**: `multiple={false}`, `trapFocus`. Depends on 1. Evidence: machine, then live.
7. **Live acceptance** on the unpackaged app, in both languages, and the acceptance report.

Slices 2, 3, 4, 5 and 6 all edit `App.tsx` and `i18n.tsx`, so they run one at a
time in that order after slice 1. Slice 3's Electron handler and slice 2's two
new modules can be written in parallel with each other; their wiring cannot.

Acceptance uses live checks against the spec for every new or changed state:
the owner chose the Remove placement from text previews and there is no image
mockup (spec, Assumptions). Each of U1 to U4 is named in the check of at least
one live gate.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|--------------------------------------|
| One desktop request added, which FR-024 first forbade | FR-018 asks for a check every ten seconds; the only existing check is a mutation that rewrites the profile | Polling that mutation stays inside the old FR-024 but writes two files per folder per check, stops during a run and takes the lease each time. Owner's ruling 2026-12-08; FR-024 reworded. |

## Post-design Constitution Check

PASS. The one interface change is the approved read-only request; it is
additive, takes no lease and stores nothing.
