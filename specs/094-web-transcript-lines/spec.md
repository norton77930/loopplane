# Feature Specification: Web Transcript Lines

**Feature Branch**: 094-web-transcript-lines
**Created**: 2026-10-15
**Status**: Draft
**Input**: Turn the remaining pill and card chrome in the conversation into lines.

## User Scenarios & Testing

### User Story 1 - Follow-up suggestions are sentences (Priority: P1)

After a turn, optional follow-up suggestions appear as short clickable sentences. Choosing one fills the composer and does not send by itself. Dismissing one removes that sentence. The suggestions are not pills.

**Why this priority**: The empty page already uses sentences. Follow-ups still look like tags.

**Independent Test**: Finish a turn that offers a suggestion, choose it, and confirm the composer receives the text without a second send. Dismiss another and confirm it disappears.

**Acceptance Scenarios**:

1. **Given** a follow-up suggestion, **When** it is shown, **Then** it is a sentence without a pill frame.
2. **Given** that suggestion, **When** the person chooses it, **Then** the composer contains that text and the turn is not sent until the person sends.
3. **Given** that suggestion, **When** the person dismisses it, **Then** that suggestion is gone and was not chosen.

---

### User Story 2 - Thinking starts as one line (Priority: P1)

A thinking block first appears as one line. Its text and frame appear only after the person opens it. Closing it returns to the line.

**Why this priority**: A collapsed tool result is already one line. Thinking is still a card, and it starts open.

**Independent Test**: Render a thinking block and confirm the text is hidden and there is no frame, then open it and confirm the text is inside a frame.

**Acceptance Scenarios**:

1. **Given** thinking text, **When** it first appears, **Then** only the line is shown and the text is hidden.
2. **Given** that line, **When** the person opens it, **Then** the text is shown inside a frame.
3. **Given** the open block, **When** the person closes it, **Then** the text is hidden again.

### Edge Cases

- No suggestions means no suggestion group.
- Empty thinking text still shows nothing.
- Copy, regenerate, fork, inspection, stop, and usage stay as they are.
- Desktop uses the same suggestion list and thinking block, so those two presentations change there.

## Requirements

### Functional Requirements

- **FR-001**: A follow-up suggestion MUST be a clickable sentence and MUST NOT use a pill frame.
- **FR-002**: Choosing a suggestion MUST place its text in the composer and MUST NOT send a turn by itself.
- **FR-003**: Dismissing a suggestion MUST remove it and MUST NOT choose it.
- **FR-004**: Thinking text MUST start hidden behind one line.
- **FR-005**: Opening that line MUST show the text in a frame. Closing it MUST hide the text again.
- **FR-006**: The change MUST NOT add a product area, copy another product's wording, mark, icons, or fonts, or change backend behavior, events, checkpoints, routes, or existing defaults.

### Key Entities

- **Follow-up sentence**: Optional text the person may place in the composer or dismiss.
- **Thinking line**: A closed summary that reveals its text only while open.

## Success Criteria

### Measurable Outcomes

- **SC-001**: A check of the shipped web app finds a follow-up suggestion as a sentence, places it in the composer on choice, and removes it on dismiss without sending.
- **SC-002**: The same kind of check finds thinking text hidden at first and visible after the line is opened.
- **SC-003**: No new dependency or server contract is introduced.

## Assumptions

- This phase follows unit 093. It does not add a desktop-window capture. The same evidence limits apply.
- The maintainer asked to start this phase, including implementation, so the review wait is waived.
- No clarification is outstanding. Units 090 through 093 are not marked verified by this work.
