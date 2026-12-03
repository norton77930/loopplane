# Feature Specification: Web Column Calm

**Feature Branch**: 093-web-column-calm
**Created**: 2026-10-15
**Status**: Draft
**Input**: Remove the remaining console chrome from the web conversation column.

## User Scenarios & Testing

### User Story 1 - Account controls leave the conversation (Priority: P1)

A person reading or starting a chat does not see settings, language, or theme across the top of the conversation. Those controls sit at the bottom of the sidebar. Inspection of the current conversation stays one control in the conversation column. While a turn is running, its status and stop stay visible. A failure and usage stay visible.

**Why this priority**: The conversation column still opens with a row of account controls.

**Independent Test**: Open the web app and confirm settings, language, and theme are in the sidebar, inspection remains with the conversation, and a running turn still shows status and stop.

**Acceptance Scenarios**:

1. **Given** the web app, **When** a conversation is shown, **Then** settings, language, and theme are at the bottom of the sidebar and not across the conversation.
2. **Given** the same conversation, **When** the person looks for inspection, **Then** it remains one control in the conversation column.
3. **Given** a running turn, **When** the column is shown, **Then** the running state and stop are visible.
4. **Given** a failure or a usage total, **When** the column is shown, **Then** that information stays visible.

---

### User Story 2 - An empty page with one greeting (Priority: P1)

An empty conversation shows the greeting and, when starting prompts exist, each prompt as a short clickable sentence. It does not show a paragraph of instructions or a row of pills.

**Why this priority**: The empty page still looks like a small dashboard above the composer card.

**Independent Test**: Open an empty conversation and confirm the greeting, the absence of the instruction line, and that each starting prompt is a sentence button.

**Acceptance Scenarios**:

1. **Given** no messages, **When** the conversation opens, **Then** the greeting is shown and the instruction line is not.
2. **Given** starting prompts, **When** they are shown, **Then** each is a clickable sentence rather than a pill, and choosing one still sends that prompt.

---

### User Story 3 - A tool result is one line until opened (Priority: P2)

A tool result first appears as one line with its name and status. The surrounding frame and the extra detail appear after the person opens it. Copy, regenerate, and fork on messages stay available.

**Why this priority**: A collapsed tool still looks like a card in the transcript.

**Independent Test**: Render a tool result and confirm it is one line while closed, then open it and confirm the frame and detail appear.

**Acceptance Scenarios**:

1. **Given** a tool result, **When** it first appears, **Then** the name and status are one line and the detail is hidden.
2. **Given** that closed result, **When** the person opens it, **Then** the detail is shown inside a frame.
3. **Given** a message, **When** it is shown, **Then** copy, regenerate, and fork remain available as they are today.

### Edge Cases

- Settings still returns focus to the settings control after the person comes back to the chat.
- A host that does not supply starting prompts shows the greeting and no prompt buttons.
- Desktop uses the same empty page and tool row, so those two presentations change there. The sidebar footer is web-only.
- Inspection, stop, and usage behavior stay reachable.

## Requirements

### Functional Requirements

- **FR-001**: Settings, language, and theme MUST sit at the bottom of the web sidebar and MUST NOT stand across the conversation.
- **FR-002**: Inspection MUST remain one control in the conversation column.
- **FR-003**: A running turn MUST keep its status and stop visible. A failure and usage MUST stay visible when they apply.
- **FR-004**: An empty conversation MUST show the greeting and MUST NOT show the instruction line.
- **FR-005**: Starting prompts MUST be clickable sentences. Choosing one MUST still submit that prompt.
- **FR-006**: A tool result MUST start as one line with its name and status. Opening it MUST show the detail in a frame.
- **FR-007**: The change MUST NOT add a product area, copy another product's wording, mark, icons, or fonts, or change backend behavior, events, checkpoints, routes, or existing defaults.

### Key Entities

- **Sidebar footer**: Settings, language, and theme for the web app.
- **Empty conversation**: Greeting plus optional starting sentences.
- **Tool line**: Name and status, with detail only while open.

## Success Criteria

### Measurable Outcomes

- **SC-001**: A check of the shipped web app finds settings, language, and theme in the sidebar and inspection in the conversation column.
- **SC-002**: The same check finds a running turn's status and stop, and still finds failure and usage when those states apply.
- **SC-003**: An empty conversation shows the greeting, no instruction line, and starting prompts as sentences that submit.
- **SC-004**: A closed tool result is one line; an opened one shows its detail. No new dependency or server contract is introduced.

## Assumptions

- This phase follows units 091 and 092. It does not add a desktop-window capture. The same evidence limits apply: the debug-port fuse is off, there is no desktop screenshot, the empty string trace is not proof of absence, and unpacked native archive mismatches are untrusted.
- The greeting text stays LoopPlane's own sentence.
- The maintainer asked to plan and implement this phase together, so the review wait between those commands is waived.
- No clarification is outstanding. Units 090, 091, and 092 are not marked verified by this work.
