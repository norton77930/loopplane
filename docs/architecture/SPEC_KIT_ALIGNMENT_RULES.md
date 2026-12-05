# Spec Kit Alignment Rules

> Which Spec Kit or documentation artifact a change must touch. Workflow order: `.specify/memory/constitution.md` (Development Workflow & Quality Gates).

## 1. When to open a new unit

Add a board row and take the next free number for:

- A user-visible new capability, a new package, a new extra, or a new outward contract (HTTP/SSE/WS/event/record schema).
- A change that needs an ADR-level decision.
- A default-behavior change (breaking byte-identity).
- Any out-of-scope change to an already **Verified** unit.
- Batched quality remediation or cross-boundary fixes (a remediation unit).

No spec needed: a single bug fix that changes no contract; ship it with a test and a CHANGELOG `[Unreleased]` entry.

## 2. spec.md

Update only for in-flight (not yet Verified) units: requirement clarification (`speckit-clarify`), acceptance-criteria fixes. A Verified unit's `specs/` directory is closed; `scripts/check_verified_specs_untouched.py` fails a pull request that edits it.

## 3. plan.md

Update only for design changes to an in-flight unit; every update MUST re-pass the Constitution Check gate (built into `speckit-plan`). Propose any needed ADR at the plan stage and get maintainer approval before implementing.

## 4. tasks.md

Only in-flight units may add or remove tasks. Checkbox drift in an older unit is **not backfilled**: record it in `docs/spec-task-audit-exceptions.md` in the same change, which `tests/contract/test_spec_task_audit.py` checks.

## 5. README.md

Update only at release boundaries or when positioning/installation changes (`RELEASE_SYNC_RULES.md`).

## 6. docs/api-reference.md

Any public symbol, endpoint, or event/record schema change updates it **within the same unit**, as part of the unit's definition of done.

## 7. AGENTS.md / CLAUDE.md

Outside the SPECKIT block, keep rules as pointers into `docs/architecture/*`; never copy rule text.

## 8. When the README is stale

MUST NOT conclude a feature is absent because the README omits it. Check the board row, then the symbols in `src/loopplane/**`, then the matching tests, and only then `docs/api-reference.md` → `specs/<unit>` → capabilities/gap-analysis → CHANGELOG.

## 9. When old checkboxes conflict with the board

The board wins. A unit listed in `docs/spec-task-audit-exceptions.md` is reconciled; ignore its checkboxes. New drift: **stop and report to a human**; do not change either side yourself.

## 10. The spec `Status:` field

Every spec still says `Draft`; the field is unmaintained. Until the maintainer decides (backfill or deprecate), MUST NOT infer completion from it, and do not backfill it.
