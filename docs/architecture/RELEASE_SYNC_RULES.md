# Release & Documentation Sync Rules

> When each status or release artifact must be synchronized. The board is the per-unit completion authority; CHANGELOG is the release record; `__version__` in `src/loopplane/__init__.py` is the released version.

## Sync matrix

| Event | Must sync | Notes |
|---|---|---|
| ADR approved | New `docs/adr/NNNN-*.md`, referenced from the unit's plan.md | Approved at the plan stage, before implementation |
| Unit Verified | Board row; a `CHANGELOG.md` **[Unreleased]** entry; `docs/api-reference.md` if the public surface changed | `scripts/release_sync_check.py` fails a release when a Verified unit has no changelog entry, but only at tag time: add the entry when the unit is Verified |
| Release | Bump `__version__`; promote [Unreleased] → `[X.Y.Z] – date`; git tag; bring `docs/capabilities.md` + `docs/gap-analysis.md` up to the released line; recalibrate the README's high-level claims | The CHANGELOG section references the ADRs it ships |
| Outward contract change (HTTP/SSE/WS/event/record schema) | `docs/api-reference.md` in the same unit; the apps' generated types | Human approval gate |
| Positioning/installation change | README + `docs/getting-started.md` together (their install sections are word-identical) | Keeps the two from diverging |

## Per-artifact rules

- **`__version__`**: bumped only in the release commit.
- **`CHANGELOG.md`**: Keep a Changelog + SemVer.
- **`docs/adr/`**: one decision per file, ascending numbers; referenced by the CHANGELOG at release time.
- **`docs/capabilities.md` / `docs/gap-analysis.md`**: brought up to the released line no later than the release; re-audit their "deferred / still open" lists every release.

## Version semantics (proposed; maintainer decides)

MINOR = a batch of new-capability units; PATCH = remediation/fixes; MAJOR reserved for contract breaks.
