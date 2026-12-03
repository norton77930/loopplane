# Quickstart: Web Chat Surface

## Prerequisites

- Repository root checkout.
- Web dependencies already installed for `apps/web`.
- No server, token, or new package.

## Checks

From the repository root:

```powershell
npm --prefix apps/web test -- src/__tests__/App.chatSurface.test.tsx src/__tests__/MessageList.test.tsx src/__tests__/Sidebar.test.tsx src/__tests__/App.chatStage.test.tsx
npm --prefix apps/web run typecheck
```

## Expected

- The sidebar check finds search before new chat and no product-name heading.
- The empty conversation centers the greeting with the composer card. The model choice and attachments are inside that card.
- A conversation that already has a message keeps the card at the bottom and shows the active-model identity inside the card.
- A user message and a LoopPlane message keep their accessible names and do not show a standing speaker label.
- Typecheck completes without errors.

## Out of scope

- Creating a git branch or commit.
- Marking unit 090, 091, or 092 verified.
- Starting the web demo. The entry shows a login until a token exists.
