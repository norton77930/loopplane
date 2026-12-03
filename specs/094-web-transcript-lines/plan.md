# Implementation Plan: Web Transcript Lines

**Branch**: `094-web-transcript-lines` | **Date**: 2026-10-15 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/094-web-transcript-lines/spec.md`

## Summary

Show follow-up suggestions as sentences, with dismiss beside them rather than as a segment of a pill. Start thinking as one closed line and draw a frame only while it is open. Choosing a suggestion still only fills the composer. No dependency or server contract change.

## Technical Context

**Language/Version**: TypeScript on the existing web app and shared transcript
**Primary Dependencies**: none added
**Storage**: none
**Testing**: Vitest rendering the shipped web app and the thinking block
**Target Platform**: web conversation; desktop inherits the shared suggestion list and thinking block
**Project Type**: presentation-only
**Performance Goals**: no extra network or render pass
**Constraints**: do not move inspection, stop, or usage; do not change copy, regenerate, or fork behavior
**Scale/Scope**: follow-up presentation and the thinking block's closed state

## Constitution Check

Pre-research and post-design: PASS.

- I: spec, checklist, plan, and tasks are the record. The maintainer asked to start this phase, including implementation, so the review wait is waived.
- II/IX: no copied wording, mark, icon, or font.
- III/IV/V/VI: no runtime, gateway, event, or checkpoint change.
- VII: evidence limits stay in the assumptions.
- VIII: no new dependency.
- X: focused tests render the shipped web app.

§E assessment: no existing default, event schema, checkpoint schema, gateway SPI, or HTTP contract changes.

## Project Structure

### Documentation (this feature)

`spec.md`, `checklists/requirements.md`, `plan.md`, `research.md`, `data-model.md`, `quickstart.md`, `tasks.md`, `analyze.md`.

### Source Code (repository root)

- `packages/cowork-presentation/src/styles.css`: sentence suggestions and the closed thinking line.
- `packages/cowork-presentation/src/components/MessageList.tsx`: thinking starts closed.
- `apps/web/src/components/ReasoningBlock.tsx`: the same closed start for the web characterization component.
- `apps/web/src/__tests__/App.transcriptLines.test.tsx`: the shipped checks.

## Decisions

- Suggestion behavior stays in the existing component. Only the presentation changes.
- Thinking starts closed in both copies of the block so the shipped transcript and its characterization agree.
- No outward contract directory.
