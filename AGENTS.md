<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan
at specs/095-desktop-workspace-tools/plan.md
<!-- SPECKIT END -->

# LoopPlane agent instructions

- Do not commit or push unless the user asks.
- No destructive git (hard reset, force push, branch deletion) and no bulk `git add`: stage named files, review the staged list, then commit.
- Never modify `openspec/` or write private paths, internal names or secrets into the repo.
- Stop and ask before changing: an event or checkpoint schema, the gateway SPI or stage order, a default value, a dependency or extra, the outward web/API contract, or a release.
- Completion status comes only from `docs/loopplane-agent-board.md`.
- The checks in `tests/contract` and CI enforce the structural rules; run the relevant tests before reporting.
- Domain references: `docs/architecture/TARGET_ARCHITECTURE_BOUNDARIES.md`, `docs/architecture/RISK_REGISTER.md`, `docs/adr/` and `.specify/memory/constitution.md`.
