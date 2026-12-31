# Architecture Risk Register

> Mistakes a future AI agent is likely to make here, and why. Severity / likelihood ∈ {High, Med, Low}. R9 and R10 are retired (stale).

## R1 — `context.py` boundary converted to top-level imports (High / High)

An IDE "organize imports" action hoists the TYPE_CHECKING-only import and nothing looks broken statically; `tests/contract/test_tools_boundary.py` fails on it.

## R2 — Unversioned event-schema change (High / Med)

- **Affected**: `src/loopplane/events/envelope.py` (`SCHEMA_VERSION`), SSE/replay/checkpoint serde
- **Why AI errs**: "just add one field" looks additive but is an outward contract change
- **Mitigation**: G2; a compatibility note, plus a version bump unless the change is an additive optional field (stored events still load without it) · **Gate**: always · **Verify**: events/webapi/checkpoint contract tests

## R3 — Gateway bypass (High / Med)

Caching or delegating `.invoke()` inside an adapter or a wrapper looks convenient (a unit-043 delegation wrapper did this); `tests/contract/test_tool_gateway.py` fails on any `.invoke(` outside `gateway/`.

## R4 — `host/assembly.py` lazy imports get "tidied" (High / Med)

- **Affected**: the optional-extra boundary; the engineering → host → assembly import cycle
- **Why AI errs**: lazy imports look like a code smell
- **Gate**: assembly wiring changes · **Verify**: `python -c "import loopplane.host"` in an extras-free environment

## R5 — Default-off / byte-identity broken (High / Med)

- **Why AI errs**: "this feature is great, let's turn it on by default"
- **Mitigation**: G5; `tests/contract/test_structure_guards.py` pins `RuntimeConfig` defaults, but byte-identity of unset knobs relies on each unit's own tests · **Gate**: always

## R6 — Checkpoint record serde breaks resume (High / Low–Med)

- **Affected**: `checkpoint/records.py`, `checkpoint/rebuild.py`
- **Why AI errs**: changing a record field without considering that old session files must still rebuild
- **Mitigation**: G3; `RECORD_SCHEMA_VERSION` · **Gate**: always · **Verify**: checkpoint contract + parity tests

## R7 — `webapi/auth_jwt.py` security logic subtly weakened (High / Low)

- **Why AI errs**: a refactor can break JWKS throttle timing or lock scope while `tests/unit/test_jwks_hardening.py` stays green
- **Mitigation**: auth-path changes need a security-focused review · **Gate**: auth-path changes

## R8 — Old tasks checkboxes misread as unfinished work (Med / High)

A naive scan sees `[ ]` and schedules the work; `docs/spec-task-audit-exceptions.md` lists the reconciled drift and `tests/contract/test_spec_task_audit.py` keeps that list exact.

## R11 — `webapi/app.py` aggregation hotspot keeps growing (Med / Med)

- **Why AI errs**: "just add one more route" is the path of least resistance; over time auth/pool/principal boundaries blur
- **Mitigation**: pass the boundaries doc §3 cautions before adding routes; split via a dedicated spec when warranted (a product decision) · **Gate**: outward contract changes

## R12 — Bulk `git add` sweeps in unrelated changes (Med / Med)

- **Why AI errs**: habitual `git add <dir>` + commit chains can sweep unrelated WIP or unreviewed files into a commit
- **Mitigation**: the staged-list review in `AGENTS.md` · **Verify**: `git status --short`, item by item

## R13 — Stale examples teach old style (Low / Med)

- **Affected**: `examples/` (covers only early capabilities)
- **Why AI errs**: agents treat examples as API templates and ignore newer guards (budget, permission modes)
- **Mitigation**: extend examples to newer capabilities (needs its own unit)

## R14 — A guard asserts the construct instead of the property (High / Med)

- **Why AI errs**: a guard written straight from the implementation mirrors the code just written, so it passes by construction. Unit 078 shipped `it("... invokes smoke from an external CWD")` asserting `toContain("Push-Location $runRoot")`, the one construct that cannot set a process working directory; every delivery run then failed closed while the guard stayed green.
- **Mitigation**: state the property, not the spelling; prove the assertion is RED against the pre-fix source (`git show HEAD:<file>`) before trusting it; prefer asserting the observable effect.

## R15 — Fail-open multi-command CI steps (High / High)

- **Why AI errs**: a `run: |` block reads like a script that stops on failure, but under `shell: powershell` GitHub reports only the **last** command's exit code and native tools do not raise.
- **Mitigation**: check `$LASTEXITCODE` after each command, or one command per step. `tests/contract/test_desktop_delivery_gate.py` guards the desktop workflow only.

## R16 — The packaged smoke passes inside a margin machine load can erase (Med / Med)

- **Affected**: `scripts/smoke-desktop-artifact.ps1` happy path; the Windows delivery job
- **Why AI errs**: the gate is green on a quiet machine. The happy scenario must reach a usable runtime inside one ten-second deadline, and a cold packaged start spends most of it (measured: 5.2 s to a window and never usable on first launch; 6.6 s and 5.7 s on later launches). When load pushes the frozen sidecar past `SIDECAR_WARMUP_MS` plus the first of `SIDECAR_INIT_TIMEOUTS_MS`, a healthy runtime is reported unavailable.
- **Mitigation**: run the packaged smoke on an idle machine; do not read a single failure as a product defect without the millisecond timeline; keep the handshake budget below the acceptance deadline so the failure is a timeout, not a hang · **Gate**: the delivery job's `-Scenario all` run
