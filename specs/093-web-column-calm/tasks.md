# Tasks: Web Column Calm

**Input**: Design documents from `specs/093-web-column-calm/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, quickstart.md

## Phase 1: Setup

- [X] T001 Record the feature directory in .specify/feature.json as specs/093-web-column-calm

## Phase 2: Foundational

- [X] T002 Record the presentation decisions in specs/093-web-column-calm/research.md and specs/093-web-column-calm/data-model.md

## Phase 3: User Story 1 - Account controls leave the conversation (Priority: P1)

**Goal**: Settings, language, and theme sit at the bottom of the web sidebar.

**Independent Test**: Render the shipped web app and confirm those three controls are in the sidebar, while inspection stays in the conversation column.

- [X] T003 [US1] Add a sidebar footer slot in apps/web/src/components/Sidebar.tsx
- [X] T004 [US1] Move settings, language, and theme into that footer from apps/web/src/App.tsx and apps/web/src/components/ChatHeader.tsx

## Phase 4: User Story 2 - One greeting (Priority: P1)

**Goal**: The empty conversation shows the greeting and sentence prompts.

**Independent Test**: Render the shipped message list with no messages.

- [X] T005 [US2] Replace the instruction line and pills in packages/cowork-presentation/src/components/MessageList.tsx
- [X] T006 [US2] Style the sentence prompts in packages/cowork-presentation/src/styles.css

## Phase 5: User Story 3 - Tool line (Priority: P2)

**Goal**: A closed tool result is one line, and opening it shows a frame.

**Independent Test**: Render a tool result closed, then open it.

- [X] T007 [US3] Draw the closed and open tool row in packages/cowork-presentation/src/styles.css

## Phase 6: Polish

- [X] T008 Cover the shipped web column in apps/web/src/__tests__/App.columnCalm.test.tsx
- [X] T009 Record the runnable checks in specs/093-web-column-calm/quickstart.md
- [X] T010 Run the quickstart checks

## Dependencies

- T004 follows T003.
- T008 follows T004, T005, and T007.
- US2 and US3 can proceed beside US1.

## Parallel example

- T005 and T007 touch different concerns of the shared stylesheet and the message list; T007 can follow T005 in that file.
- T003 can run beside T005.

## Implementation strategy

- MVP is User Story 1: the conversation column no longer carries account controls.
- User Story 2 and User Story 3 are the empty page and the tool line.
