# Tasks: Web Chat Stage

## Phase 1: Record

- [X] T001 Write the desktop chat analysis, including hierarchy and evidence limits, in specs/091-web-chat-stage/research.md
- [X] T002 Write specs/091-web-chat-stage/spec.md and a complete specs/091-web-chat-stage/checklists/requirements.md with the analysis assumptions and no clarification markers
- [X] T003 Point .specify/feature.json at specs/091-web-chat-stage without creating a branch

## Phase 2: Plan

- [X] T004 Write specs/091-web-chat-stage/plan.md and this tasks.md
- [X] T005 Record the cross-artifact analyze pass in specs/091-web-chat-stage/analyze.md and fix blocking inconsistencies before product edits

## Phase 3: Web conversation stage

**Goal**: FR-001 through FR-010 on the shipped web conversation.

**Independent Test**: Render the shipped web app once with no messages and once with a message.

- [X] T006 Add apps/web/src/__tests__/App.chatStage.test.tsx covering the empty stage, the thread stage, the composer slot, reduced header text, visible running, error, stop, and usage text, settings and inspect names, the active-model label outside the header, and search before new chat
- [X] T007 Keep the optional stage on packages/cowork-presentation/src/components/AppShell.tsx so an omitted stage leaves the desktop layout unchanged
- [X] T008 Pass the empty or thread stage from apps/web/src/App.tsx and place the active-model label with the composer
- [X] T009 Quiet the standing header, center the empty stage, and stop forcing date-group capitals in apps/web/src/styles.css
- [X] T010 Put search before new chat in apps/web/src/components/Sidebar.tsx and add the search placeholder in apps/web/src/i18n/strings.ts

## Phase 4: Check

- [X] T011 Run the new test, the existing shell, session, and capability header tests, and apps/web typecheck. Do not commit.
