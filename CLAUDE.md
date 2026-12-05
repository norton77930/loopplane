<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan
at specs/095-desktop-workspace-tools/plan.md
<!-- SPECKIT END -->

# LoopPlane Claude Instructions

- Follow the rules in `AGENTS.md` (both the Claude and Codex integrations stay); this file adds only what is specific to Claude Code.
- The SPECKIT block above is tool-managed in `AGENTS.md` only (`.specify/extensions/agent-context/agent-context-config.yml`), so this copy is updated by hand in the same change; `tests/contract/test_agent_text_consistency.py` fails when the two differ.
- Run read-only audits and research in plan mode; use ExitPlanMode only for plans that will write files. Plan files live outside the repo and are never committed.
