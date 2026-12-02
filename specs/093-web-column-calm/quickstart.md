# Quickstart: Web Column Calm

## Prerequisites

- Repository root checkout.
- Web dependencies already installed for `apps/web`.
- No server, token, or new package.

## Checks

From the repository root:

```powershell
npm --prefix apps/web test -- src/__tests__/App.columnCalm.test.tsx src/__tests__/App.chatSurface.test.tsx src/__tests__/App.capabilities.test.tsx src/__tests__/ChatHeader.test.tsx
npm --prefix apps/web run typecheck
```

The shared empty-page check is:

```powershell
npm --prefix packages/cowork-presentation test -- src/__tests__/empty-state.test.tsx
```

## Expected

- Settings, language, and theme are in the sidebar. Inspection is in the conversation column.
- A running turn shows its status and stop.
- An empty conversation shows the greeting, no instruction line, and starting prompts as sentences.
- A closed tool result has no detail. Opening it shows the detail.
- Typecheck completes without errors.

## Out of scope

- Creating a git branch or commit.
- Marking unit 090, 091, 092, or 093 verified.
