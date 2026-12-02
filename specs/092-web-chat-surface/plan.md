# Implementation Plan: Web Chat Surface

**Branch**: `092-web-chat-surface` | **Date**: 2026-10-15 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/092-web-chat-surface/spec.md`

## Summary

Finish the conversation surface left thin by unit 091. The web sidebar drops its product-name heading and reveals star and the session menu on hover or focus, while a starred chat keeps its star. The existing composer surface is the one card: model identity, model choice, and attachments stay inside it, and the empty stage centers that card with the greeting. The shared transcript stops printing "You" and "LoopPlane" above each message and keeps the accessible names. No dependency or server contract change.

## Technical Context

**Language/Version**: TypeScript on the existing web app and shared transcript
**Primary Dependencies**: none added
**Storage**: none
**Testing**: Vitest rendering the shipped `App`, `Sidebar`, and `MessageList`
**Target Platform**: web conversation; desktop receives the shared transcript change only
**Project Type**: presentation-only
**Performance Goals**: no extra network or render pass
**Constraints**: do not copy reference wording, marks, icons, or fonts; do not change 090 or mark any unit verified
**Scale/Scope**: sidebar heading and row chrome, composer card presentation, speaker labels

## Constitution Check

Pre-research and post-design: PASS.

- I: spec, checklist, plan, and tasks are the record for this unit. The maintainer asked to plan and implement in the same request, so the review wait between those commands was waived. This formal pass checks the completed unit in place. Units 090 and 091 stay unverified.
- II/IX: hierarchy reference only. No copied wording, mark, icon, or font.
- III/IV/V/VI: no runtime, gateway, event, or checkpoint change.
- VII: evidence limits stay in the assumptions.
- VIII: no new dependency.
- X: focused tests render the shipped components.

§E assessment: no existing default, event schema, checkpoint schema, gateway SPI, or HTTP contract changes.

## Project Structure

### Documentation (this feature)

`spec.md`, `checklists/requirements.md`, `plan.md`, `tasks.md`, `analyze.md`.

### Source Code (repository root)

- `packages/cowork-presentation/src/components/MessageList.tsx`: remove the standing speaker elements. Keep `aria-label`.
- `apps/web/src/components/Sidebar.tsx`: remove the product-name heading. Mark a starred chat on its star button.
- `apps/web/src/styles.css`: quiet row chrome, flatten the model choice into the card, and tighten the empty stack.
- `apps/web/src/__tests__/MessageList.test.tsx` and `apps/web/src/__tests__/App.chatSurface.test.tsx`: the shipped checks.

## Decisions

- The card is the existing `.composer-surface`. Extras already render inside it; this phase stops the model choice looking like a second bordered control.
- Speaker labels are removed from the shared transcript because the web list is that component. Desktop shell structure is not edited.
