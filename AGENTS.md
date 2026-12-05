<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan
at specs/095-desktop-workspace-tools/plan.md
<!-- SPECKIT END -->

# LoopPlane Codex Instructions

## Working Rules

- The SPECKIT block above is managed by Spec Kit tooling: refresh it with the agent-context command, never by hand.
- Both the Claude and Codex integrations stay: `.claude/`, `CLAUDE.md`, `.agents/` and `AGENTS.md` are not cleanup targets.
- Use `.agents/skills/loopplane-roadmap-autopilot` only when the user explicitly asks for autopilot or `/loop`. Outside it, do not commit or push unless the user asks.
- Never modify `openspec/` (a private reference corpus) or write private paths, internal names or secrets into the repo.
- No destructive git (`reset --hard`, force push, branch deletion) and no bulk `git add`: add files one by one and review the staged list as a separate step before committing.
- Load-bearing paths: `src/loopplane/model/`, `src/loopplane/errors.py`, `src/loopplane/events/`, `src/loopplane/context.py`, `src/loopplane/gateway/`, `src/loopplane/host/assembly.py`. Before editing one, grep its inbound imports and read its block in `docs/architecture/TARGET_ARCHITECTURE_BOUNDARIES.md`.
- Start-of-work checklist, source-of-truth ladder and report format: `docs/architecture/AI_HANDOFF_OPERATING_TEMPLATE.md`. Completion status comes only from `docs/loopplane-agent-board.md`.

## Human Approval Gates

- Stop and ask before any change listed in `docs/architecture/AI_HANDOFF_OPERATING_TEMPLATE.md` §E: event or checkpoint schema, gateway SPI or stage order, a default value, a dependency or extra, the outward web/API contract, a release.
