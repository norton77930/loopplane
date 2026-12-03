# Research: Web Transcript Lines

## Decision: Restyle suggestions instead of replacing them

**Rationale**: Choosing a suggestion already fills the composer, and dismissing one already removes it. The pill frame is the part that still looks like a tag. A sentence with a separate dismiss control keeps that behavior.

**Alternatives considered**: Removing dismiss. Rejected because the person can already set a suggestion aside without choosing it.

## Decision: Start thinking closed

**Rationale**: A tool result already starts as one line. Thinking currently starts open inside a frame, so the transcript opens with a card. Closing it by default matches the tool line. Opening it shows the text in a frame.

**Alternatives considered**: Leaving it open and only removing the border. Rejected because the text would still occupy the column before the person asks for it.
