# Quickstart: Web Transcript Lines

## Prerequisites

- Repository root checkout.
- Web dependencies already installed for `apps/web`.
- No server, token, or new package.

## Checks

From the repository root:

```powershell
npm --prefix apps/web test -- src/__tests__/App.transcriptLines.test.tsx src/__tests__/App.followUpSuggestions.test.tsx src/__tests__/App.test.tsx src/__tests__/ReasoningBlock.test.tsx
npm --prefix apps/web run typecheck
```

## Expected

- A follow-up suggestion is a sentence. Choosing it fills the composer and does not send. Dismissing it removes it.
- Thinking text is hidden until the line is opened, then visible.
- Typecheck completes without errors.

## Out of scope

- Creating a git branch or commit.
- Marking unit 090, 091, 092, 093, or 094 verified.
