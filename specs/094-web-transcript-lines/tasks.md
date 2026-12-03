# Tasks: Web Transcript Lines

**Input**: Design documents from `specs/094-web-transcript-lines/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, quickstart.md

## Phase 1: Setup

- [X] T001 Record the feature directory in .specify/feature.json as specs/094-web-transcript-lines

## Phase 2: Foundational

- [X] T002 Record the presentation decisions in specs/094-web-transcript-lines/research.md and specs/094-web-transcript-lines/data-model.md

## Phase 3: User Story 1 - Follow-up sentences (Priority: P1)

**Goal**: Suggestions are sentences with a separate dismiss control.

**Independent Test**: Render the shipped web app, choose a suggestion, and dismiss one.

- [X] T003 [US1] Restyle follow-up suggestions as sentences in packages/cowork-presentation/src/styles.css
- [X] T004 [US1] Cover choice and dismiss on the shipped app in apps/web/src/__tests__/App.transcriptLines.test.tsx

## Phase 4: User Story 2 - Thinking starts closed (Priority: P1)

**Goal**: Thinking text starts hidden and appears in a frame only while open.

**Independent Test**: Render a thinking block closed, then open it.

- [X] T005 [US2] Start thinking closed in packages/cowork-presentation/src/components/MessageList.tsx and apps/web/src/components/ReasoningBlock.tsx
- [X] T006 [US2] Draw the closed and open thinking line in packages/cowork-presentation/src/styles.css

## Phase 5: Polish

- [X] T007 Record the runnable checks in specs/094-web-transcript-lines/quickstart.md
- [X] T008 Run the quickstart checks

## Dependencies

- T004 follows T003.
- T006 can follow T005.
- US1 and US2 can proceed together after T002.

## Parallel example

- T003 and T005 can run together.
- T004 waits for both presentations when one test covers both.

## Implementation strategy

- MVP is User Story 1: suggestions no longer look like pills.
- User Story 2 brings thinking in line with the closed tool row.
