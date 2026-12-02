# Feature Specification: Web Chat Stage

**Feature Branch**: 091-web-chat-stage
**Created**: 2026-10-15
**Status**: Draft
**Input**: Align the LoopPlane web conversation with the chat hierarchy recorded from the installed Claude desktop app, using only surfaces LoopPlane already has.

## User Scenarios & Testing

### User Story 1 - Start from a quiet empty conversation (Priority: P1)

A signed-in person opens the web app with no messages yet and sees a greeting and the composer together in the middle of the conversation, with search and new chat in the sidebar.

**Why this priority**: The first screen is what makes the product feel like a conversation instead of a control panel.

**Independent Test**: Open the web app with no messages and confirm the greeting and composer sit together in the conversation column, search precedes new chat, and the active-model identity is with the composer when a session has one.

**Acceptance Scenarios**:

1. **Given** no messages, **When** the conversation opens, **Then** the greeting and the composer are centered together rather than pinned to the bottom.
2. **Given** the sidebar, **When** it lists search and new chat, **Then** search comes first.
3. **Given** a session that has a model, **When** the empty or active conversation is shown, **Then** that model identity is with the composer and not in the standing header.

---

### User Story 2 - Continue a conversation with the composer at the bottom (Priority: P1)

A person who already has messages reads them from the top of the column and writes at the bottom.

**Why this priority**: Centering is only for the empty start. An existing transcript must keep the writing place at the end of the reading place.

**Independent Test**: Open a conversation that already contains a message and confirm the composer follows the transcript at the bottom of the column.

**Acceptance Scenarios**:

1. **Given** at least one message, **When** the conversation is shown, **Then** the composer is at the bottom of the column.
2. **Given** the person sends the first message, **When** that message appears, **Then** the stage leaves the centered empty arrangement.

---

### User Story 3 - Keep run controls without a standing header bar (Priority: P2)

A person can still see that a turn is running, that the connection failed, how to stop, and how much has been used, and can still reach settings and inspection. Brand, idle, and ended status, and the written labels of settings and inspect, do not form a standing bar over the transcript.

**Why this priority**: The analysis reduced the bar. It did not remove stop, failure, or usage.

**Independent Test**: With no turn running, confirm brand, idle, and ended are not presented as a bar and that settings and inspect remain reachable by name. Start a turn and confirm running and stop are visible. Produce a usage total and confirm it is visible. Force a connection failure and confirm the error state is visible.

**Acceptance Scenarios**:

1. **Given** an idle or ended conversation, **When** the person looks at the conversation column, **Then** brand, idle, and ended are not a standing header bar.
2. **Given** settings and inspect, **When** assistive technology lists buttons, **Then** both still have their names.
3. **Given** a running turn, **When** the column is shown, **Then** the running state and stop are visible.
4. **Given** a recorded usage total, **When** the column is shown, **Then** the usage text is visible.
5. **Given** a failed connection, **When** the column is shown, **Then** the error state is visible.

### Edge Cases

- Settings is open, so the conversation column is not the centered stage.
- The active session model differs from the model chosen for the next new chat.
- A date group such as today or yesterday is shown; its label is not forced into all capitals.
- The same shell is used by the desktop app without selecting an empty or thread stage; that desktop layout stays as it was.
- Unusually long session titles do not move search after new chat.

## Requirements

### Functional Requirements

- **FR-001**: An empty web conversation MUST place the greeting and the composer together in the center of the conversation column.
- **FR-002**: A web conversation that already has one or more messages MUST place the composer at the bottom of the column.
- **FR-003**: Sending the first message MUST leave the centered empty arrangement.
- **FR-004**: Sidebar search MUST appear before new chat.
- **FR-005**: Sidebar date-group labels MUST NOT be forced into all capitals.
- **FR-006**: The active-model identity MUST sit with the composer, not in the standing header.
- **FR-007**: Brand, idle status, and ended status MUST NOT be presented as a standing header bar. Settings and inspect text labels MUST NOT be presented as that bar. Settings and inspect MUST keep accessible names.
- **FR-008**: Running state, error state, stop, and usage MUST stay visible when each applies.
- **FR-009**: When no empty-or-thread stage is selected, the desktop shell layout MUST stay as it was.
- **FR-010**: The change MUST NOT add a product area LoopPlane does not already have, MUST NOT copy the reference app's wording, mark, icons, or fonts, and MUST NOT change backend behavior, events, checkpoints, routes, or existing defaults.

### Key Entities

- **Conversation stage**: Empty when the web conversation has no messages and settings is closed; otherwise a thread. Omitted on the desktop shell.
- **Composer**: The existing place to write, choose a model, and attach files.
- **Sidebar**: The existing list of sessions, search, and new chat.

## Success Criteria

### Measurable Outcomes

- **SC-001**: In a check of the shipped web conversation, an opening with no messages shows the greeting and composer together in the center, and an opening that already has a message shows the composer at the bottom.
- **SC-002**: The same check finds search before new chat, the active-model identity outside the standing header, settings and inspect still named, and running, error, stop, and usage text still present when those states apply.
- **SC-003**: Brand, idle, ended, and the written settings and inspect labels are not a standing bar, and date-group labels are not forced into capitals.
- **SC-004**: A desktop rendering that does not select a stage keeps the previous shell arrangement. No new dependency and no server contract change are introduced.

## Assumptions

- The hierarchy above is taken from the 2026-10-15 desktop inspection in `research.md`. That inspection did not attach a live debug port because Electron fuse `EnableNodeCliInspectArguments` is disabled, and it has no desktop-window screenshot.
- A trace for the literal `claude.ai` over the two parsed main-window files matched nothing. That empty result is not proof the string is absent elsewhere. Unpacked native archive mismatches were treated as untrusted bytes.
- Message bubbles, dark theme, and an in-thread toolbar were not observed and stay unchanged.
- LoopPlane's own greeting, button names, and type remain. The reference catalog's phrases are evidence of hierarchy only.
- Unit 090 stays unfinished and is not marked verified. This feature is not marked verified until a later maintainer review.
- No clarification is outstanding. The bounds above are the decisions for this unit.
