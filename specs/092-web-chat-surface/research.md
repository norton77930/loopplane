# Research: Web Chat Surface

## Decision: Keep the existing composer surface as the one card

**Rationale**: The writing place, model choice, and attachments already render inside one surface. A second card would duplicate that control. This phase only stops the model choice from looking like a separate bordered toolbar and centers that surface with the greeting when the conversation is empty.

**Alternatives considered**: Building a new composer component. Rejected because the behavior already exists and a new component would change the desktop shell that shares the transcript path.

## Decision: Remove standing speaker labels from the shared transcript

**Rationale**: The web message list is the shared transcript component. Printing "You" and "LoopPlane" above each message is the log-record look this phase removes. The accessible names stay, so assistive technology can still tell the messages apart. Desktop receives that same transcript change and no shell change.

**Alternatives considered**: Hiding the labels with web-only styling. Rejected because the words would remain in the document and still read as standing labels.

## Decision: Leave star, rename, and delete in place

**Rationale**: The sidebar's standing items are search, new chat, and date groups. Row actions stay reachable on hover, focus, and for a starred chat. Removing them would drop existing session management.

**Alternatives considered**: Deleting the row actions. Rejected because the request was to quiet the sidebar, not to remove session controls.

## Decision: No new server contract

**Rationale**: The technical context has no unresolved clarification. No dependency, event, checkpoint, route, or default changes. Interface contracts are omitted because this feature exposes no new outward contract.

**Alternatives considered**: Adding a UI contract directory for the existing composer. Rejected because it would describe current controls rather than a new interface.
