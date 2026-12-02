# Research: Web Column Calm

## Decision: Put account controls in the web sidebar footer

**Rationale**: Settings, language, and theme are account preferences, not part of reading a conversation. Inspection stays with the conversation because it describes the current chat. Running status, stop, failure, and usage stay visible there too.

**Alternatives considered**: Hiding the header labels while leaving the buttons in place. Rejected because the buttons are still a standing row. Moving inspection into the sidebar was rejected because it is about the open conversation.

## Decision: Keep the greeting and turn prompts into sentences

**Rationale**: The empty page already has LoopPlane's greeting. The instruction line and pill shape are the dashboard look. The prompts stay, and choosing one still submits that text.

**Alternatives considered**: Removing the prompts entirely. Rejected because they are an existing way to start, and a host can already supply its own set.

## Decision: Change the closed tool row in the shared stylesheet

**Rationale**: The transcript already collapses tool detail. The remaining card frame is what makes a closed result look like a panel. Opening it restores the frame. Desktop uses this transcript, so it gets the same line.

**Alternatives considered**: A web-only override that leaves the shared card unchanged. Rejected because the shipped web transcript uses the shared tool row.
