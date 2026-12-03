# Feature Specification: Web Chat Surface

**Feature Branch**: 092-web-chat-surface
**Created**: 2026-10-15
**Status**: Draft
**Input**: Make the LoopPlane web conversation read as a chat: a quiet sidebar, one composer card, and a transcript without standing speaker labels.

## User Scenarios & Testing

### User Story 1 - A sidebar for finding and starting chats (Priority: P1)

A person opens the web app and uses the sidebar to search, start a chat, and scan chats by date. The product name is not a standing heading above those controls. Rename, delete, and star remain available without sitting on every row as permanent chrome.

**Why this priority**: The sidebar is the first thing that still looks like an admin list.

**Independent Test**: Open the sidebar and confirm search, new chat, and date groups are the standing items, and that star and the session menu are still reachable.

**Acceptance Scenarios**:

1. **Given** the sidebar, **When** it is shown, **Then** search comes before new chat, and there is no standing product-name heading.
2. **Given** a chat row, **When** the person points at it or moves focus into it, **Then** star and the session menu are available. A starred chat keeps its star visible.

---

### User Story 2 - One composer card (Priority: P1)

On an empty conversation the greeting and one composer card sit together in the middle. The model identity, the model choice, and attachments sit inside that card. A conversation that already has messages keeps the same card at the bottom.

**Why this priority**: The writing place is still a form under a separate toolbar.

**Independent Test**: Open an empty conversation and a conversation that has a model, and confirm the greeting, the model identity, the model choice, and attachments are inside one card.

**Acceptance Scenarios**:

1. **Given** no messages, **When** the conversation opens, **Then** the greeting and the composer card are centered together.
2. **Given** a session model, **When** the card is shown, **Then** the model identity and the model choice are inside the card, with attachments.
3. **Given** at least one message, **When** the conversation is shown, **Then** the same card is at the bottom.

---

### User Story 3 - A transcript without standing speaker labels (Priority: P2)

A person reads user text as a bubble and LoopPlane text as the body of the column. The words "You" and "LoopPlane" are not printed above each message. Assistive technology can still tell the two apart.

**Why this priority**: Speaker labels make every turn look like a log record.

**Independent Test**: Render a user message and a LoopPlane message and confirm the visible speaker words are absent while each message keeps its accessible name.

**Acceptance Scenarios**:

1. **Given** a user message, **When** it is shown, **Then** the text is in a bubble and the visible speaker label is absent.
2. **Given** a LoopPlane message, **When** it is shown, **Then** the text is the message body and the visible speaker label is absent.
3. **Given** either message, **When** assistive technology reads it, **Then** the existing message name is still present.

### Edge Cases

- A starred chat stays marked when the pointer is elsewhere.
- Settings hides the conversation column; the card is not centered in that mode.
- Desktop uses the same transcript component, so it loses the same standing speaker labels. Its shell is otherwise unchanged.
- Copy, fork, and regenerate stay available on the message.

## Requirements

### Functional Requirements

- **FR-001**: The web sidebar MUST present search, then new chat, then date groups, without a standing product-name heading.
- **FR-002**: Star and the session menu MUST remain reachable from a chat row. A starred chat MUST keep its star visible.
- **FR-003**: An empty web conversation MUST center the greeting with one composer card.
- **FR-004**: The model identity, model choice, and attachments MUST sit inside that card.
- **FR-005**: A conversation with messages MUST keep that card at the bottom.
- **FR-006**: User and LoopPlane messages MUST NOT show a standing speaker label. Each MUST keep its existing accessible name.
- **FR-007**: The change MUST NOT add a product area, copy the reference app's wording, mark, icons, or fonts, or change backend behavior, events, checkpoints, routes, or existing defaults.

### Key Entities

- **Composer card**: The existing writing surface, including model and attachments.
- **Transcript**: User bubbles and LoopPlane message bodies.
- **Sidebar**: Search, new chat, and dated chats.

## Success Criteria

### Measurable Outcomes

- **SC-001**: A check of the shipped web sidebar finds search before new chat and no product-name heading.
- **SC-002**: The same check finds the model identity, model choice, and attachments inside the composer card, centered with the greeting when there are no messages and at the bottom when there are messages.
- **SC-003**: A user message and a LoopPlane message render without visible speaker labels and keep their accessible names.
- **SC-004**: No new dependency and no server contract change are introduced.

## Assumptions

- This phase continues the hierarchy in `specs/091-web-chat-stage/research.md`. It does not add a new desktop-window capture. The same evidence limits apply: the debug-port fuse is off, there is no desktop screenshot, the empty `claude.ai` trace is not proof of absence, and unpacked native archive mismatches are untrusted.
- Message bubbles, dark theme, and an in-thread toolbar stay as they are, except that standing speaker labels are removed.
- LoopPlane's own greeting, button names, and type stay. No clarification is outstanding.
- Unit 090 and unit 091 are not marked verified. This feature is not marked verified until a later maintainer review.
