# AI Handoff Operating Template

> The start-of-work template for AI agents working on this repo, used with `AGENTS.md`.

## A. Reading order

1. This file
2. `.specify/memory/constitution.md` (IV–VI are the boundaries, VII is public safety)
3. `docs/architecture/TARGET_ARCHITECTURE_BOUNDARIES.md` (which block owns what you touch)
4. `docs/loopplane-agent-board.md` (current state)
5. The active unit's `specs/<unit>/{spec,plan,tasks}.md`
6. For load-bearing areas: `docs/architecture/RISK_REGISTER.md`
7. README last, and only as positioning.

## B. Source-of-truth priority

`src` + `tests` + `pyproject.toml` > board (the only completion authority) > `docs/api-reference.md` > `specs/` > capabilities/gap-analysis > CHANGELOG > README.
Never infer completion from spec `Status:` (unmaintained) or from unchecked boxes in older units' tasks.md (see `docs/architecture/SPEC_KIT_ALIGNMENT_RULES.md` §9–10).

## C. Before every edit

1. Read the owning block of `TARGET_ARCHITECTURE_BOUNDARIES.md`: its forbidden deps and AI cautions.
2. Read the package's `__init__.py` docstring and `__all__`.
3. Locate the matching tests (`test_<pkg>_core` / `test_<pkg>_boundary` / `test_<pkg>_us*`).
4. Does the change touch a default, an event or record schema, the gateway SPI or an outward HTTP contract? Then pass the §E gate first.

## D. Architecture invariants

See `TARGET_ARCHITECTURE_BOUNDARIES.md` §0 (G1–G8).

## E. Human approval gates (stop first, then ask)

- Event / checkpoint record schema changes; gateway SPI or stage-order changes; `PolicyVerdict` type changes.
- Loosening any Constitution IV–VI boundary; amending the constitution.
- New external dependencies or extras; any default-value change.
- Outward webapi HTTP/SSE/WS contract changes (the apps depend on generated types).
- Releases (`__version__` / CHANGELOG / tag).
- Any operation that could touch `openspec/`, private paths or credentials.

## G. Verification notes

- Known flakes: `tests/integration/test_examples_smoke.py` (timeouts under full-suite load) and `test_us2_mcp` (CPU contention). On failure, re-run in isolation before drawing conclusions.
- Do not run the full pytest suite at the same time as a multi-agent workflow (a past source of MCP timeout flakes).

## H. Completion report

1. What changed, and which files.
2. Verification: what ran and the literal results, including failures; what was skipped and why. Never claim what was not verified (targeted tests are not "full suite passed").
3. Whether a §E gate was touched, and its approval record.
4. Known limitations and follow-up risks.

## I. Rollback

- Each unit or patch is a single `git revert`-able commit (Constitution X).
- Schema or contract changes: write the forward/backward compatibility note before implementing.
