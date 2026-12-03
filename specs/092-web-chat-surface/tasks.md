# Tasks: Web Chat Surface

**Input**: Design documents from `specs/092-web-chat-surface/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, quickstart.md

## Phase 1: Setup

- [X] T001 Record the feature directory in .specify/feature.json as specs/092-web-chat-surface

## Phase 2: Foundational

- [X] T002 Record presentation decisions in specs/092-web-chat-surface/research.md and specs/092-web-chat-surface/data-model.md

## Phase 3: User Story 1 - Quiet sidebar (Priority: P1)

**Goal**: Search, new chat, and date groups are the standing sidebar items.

**Independent Test**: Render the shipped sidebar and confirm search precedes new chat, the product-name heading is absent, and a starred chat keeps its star.

- [X] T003 [US1] Remove the standing product-name heading and mark starred chats in apps/web/src/components/Sidebar.tsx
- [X] T004 [US1] Reveal star and the session menu on hover or focus in apps/web/src/styles.css

## Phase 4: User Story 2 - One composer card (Priority: P1)

**Goal**: The greeting and one card hold the model identity, model choice, and attachments.

**Independent Test**: Render the shipped app with no messages and with one message.

- [X] T005 [US2] Flatten the model choice into the card and tighten the empty stack in apps/web/src/styles.css
- [X] T006 [US2] Cover the card, empty stage, and thread stage in apps/web/src/__tests__/App.chatSurface.test.tsx

## Phase 5: User Story 3 - Transcript without speaker labels (Priority: P2)

**Goal**: Messages keep their accessible names and drop standing speaker labels.

**Independent Test**: Render the shipped message list with a user message and a LoopPlane message.

- [X] T007 [US3] Remove standing speaker labels in packages/cowork-presentation/src/components/MessageList.tsx
- [X] T008 [US3] Assert accessible names and absent speaker labels in apps/web/src/__tests__/MessageList.test.tsx

## Phase 6: Polish

- [X] T009 Record the runnable checks in specs/092-web-chat-surface/quickstart.md
- [X] T010 Run the quickstart checks for apps/web

## Dependencies

- US1, US2, and US3 can be implemented independently.
- T006 reads the sidebar and the card, so it follows T003 and T005.
- T010 follows T006 and T008.

## Parallel example

- T004 and T007 touch different files and can run together.
- T006 and T008 touch different test files and can run together after their components exist.

## Implementation strategy

- MVP is User Story 1 plus User Story 2: the sidebar and the composer card.
- User Story 3 is the transcript increment.
- All three stories are already present in the working tree. This task list records that completed work. It does not reopen it.
