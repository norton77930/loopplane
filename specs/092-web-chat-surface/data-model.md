# Data Model: Web Chat Surface

No stored records change. These are the presentation entities from the specification.

## Sidebar

- Standing items, in order: search, new chat, date groups.
- No standing product-name heading.
- A chat row may be starred. Star and the session menu are reachable when the row is pointed at or focused. A starred chat keeps its star visible.

## Composer card

- One writing surface.
- Contains the prompt, the active-model identity when a session has one, the model choice, and attachments.
- Empty conversation: centered with the greeting.
- Conversation with messages: the same card at the bottom.

## Transcript

- A user message is a bubble.
- A LoopPlane message is the message body.
- Neither shows a standing speaker label.
- Each keeps its existing accessible name.
- Copy, fork, and regenerate remain available.

## State

- Empty stage when the web conversation has no messages and settings is closed.
- Thread stage otherwise.
- Opening settings leaves the centered stage.
