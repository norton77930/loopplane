# Implementation Plan: Web Chat Stage

**Branch**: `091-web-chat-stage` | **Date**: 2026-10-15 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/091-web-chat-stage/spec.md`

## Summary

Keep the web conversation hierarchy recorded in `research.md`. An empty conversation centers the greeting with the composer. A conversation that already has messages leaves the composer at the bottom. The standing header no longer presents brand, idle, ended, or the written settings and inspect labels. Running, error, stop, and usage stay visible, and settings and inspect keep their accessible names. The active-model label sits with the composer. Sidebar search precedes new chat, and date-group labels are not forced into capitals. The desktop shell is unchanged when it does not select a stage. No dependency, backend behavior, event, checkpoint, route, or default changes.

## Technical Context

**Language/Version**: TypeScript on the existing web app
**Primary Dependencies**: none added
**Storage**: none
**Testing**: Vitest in `apps/web`, rendering the shipped `App` and `ChatHeader`
**Target Platform**: the existing web conversation surface
**Project Type**: presentation-only
**Performance Goals**: no extra network or render pass
**Constraints**: desktop layout stays when the stage is omitted; reference wording, mark, icons, and fonts are not copied
**Scale/Scope**: one optional shell stage, web stylesheet overrides, sidebar order, and the model label's place

## Constitution Check

Pre-research and post-design: PASS.

- I: this spec, checklist, plan, and tasks precede the recorded verification. Unit 090 is left unfinished and is not marked verified.
- II/IX: the desktop inspection is a hierarchy reference. No reference source, wording, mark, icon, or font is copied.
- III/IV/V/VI: no harness, runtime boundary, gateway, event, or checkpoint change.
- VII: the report states evidence limits and does not claim a screenshot match.
- VIII: no new dependency.
- X: one focused web test renders the shipped shell on the empty path and the thread path.

§E assessment: no existing default, event schema, checkpoint schema, gateway SPI, or HTTP contract changes.

## Project Structure

### Documentation (this feature)

`spec.md`, `checklists/requirements.md`, `plan.md`, `research.md` (the desktop analysis), `tasks.md`, `analyze.md`.

### Source Code (repository root)

- `packages/cowork-presentation/src/components/AppShell.tsx`: optional `chatStage`. Omitted leaves the previous desktop arrangement.
- `apps/web/src/App.tsx`: pass `empty` only when settings is closed and there are no messages; otherwise `thread`. Place the active-model label in the composer extras.
- `apps/web/src/styles.css`: center the empty stage, quiet the standing header, and stop forcing date-group capitals. These rules load only with the web app.
- `apps/web/src/components/Sidebar.tsx` and `apps/web/src/i18n/strings.ts`: search before new chat, with a search placeholder in English and zh-TW.
- `apps/web/src/__tests__/App.chatStage.test.tsx`: the shipped empty and thread paths.
- `apps/web/src/__tests__/App.shell.test.tsx`: the stage attribute on the shipped shell.

## Decisions

- The stage is a shell attribute, not a second layout component. `empty` centers the column. `thread` keeps the existing bottom composer.
- Header reduction is presentation in the web stylesheet. The accessible names of settings and inspect stay in the buttons.
- The active-model sentence stays the existing LoopPlane sentence so the session-model check still has the same words, and it moves out of the header.
