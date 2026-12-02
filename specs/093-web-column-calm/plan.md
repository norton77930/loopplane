# Implementation Plan: Web Column Calm

**Branch**: `093-web-column-calm` | **Date**: 2026-10-15 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/093-web-column-calm/spec.md`

## Summary

Move settings, language, and theme to the bottom of the web sidebar. Leave inspection, running status, stop, failure, and usage with the conversation. Show an empty conversation as the existing greeting plus sentence prompts, without the instruction line or pills. Draw a closed tool result as one line, and add the frame only while it is open. No dependency or server contract change.

## Technical Context

**Language/Version**: TypeScript on the existing web app and shared transcript
**Primary Dependencies**: none added
**Storage**: none
**Testing**: Vitest rendering the shipped web app, message list, and tool row
**Target Platform**: web conversation column; desktop inherits the empty page and tool line
**Project Type**: presentation-only
**Performance Goals**: no extra network or render pass
**Constraints**: do not copy reference wording, marks, icons, or fonts; do not mark 090, 091, or 092 verified
**Scale/Scope**: header controls, empty state, closed tool row

## Constitution Check

Pre-research and post-design: PASS.

- I: spec, checklist, plan, and tasks are the record. The maintainer asked to start this phase after the written plan, including implementation, so the review wait is waived.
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

- `apps/web/src/components/ChatHeader.tsx`: conversation controls only.
- `apps/web/src/components/Sidebar.tsx`: optional footer.
- `apps/web/src/App.tsx`: place settings, language, and theme in that footer.
- `packages/cowork-presentation/src/components/MessageList.tsx`: greeting and sentence prompts.
- `packages/cowork-presentation/src/styles.css`: sentence prompts and the closed tool line.
- `apps/web/src/__tests__/App.columnCalm.test.tsx`: the shipped web check.

## Decisions

- The sidebar footer is web-only. Desktop does not gain those account controls.
- The empty page and tool line live in the shared transcript, so desktop follows them.
- No outward contract directory. This phase exposes no new interface.
