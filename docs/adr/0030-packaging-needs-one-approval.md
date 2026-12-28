# ADR 0030: Packaging the desktop needs one approval, on the pull request at hand

- **Status**: **Proposed** (2026-12-29). No code changes until the maintainer accepts it.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It replaces two rules of **ADR 0015**: three
  reviews on one pull request (D15, and the delivery job in D14), and dependency files that
  stay as the second review accepted them (D14). The same rules in
  `delivery-and-human-gate.md` of unit 078 (§1, §6, §9 and §10) no longer hold. Verified
  units are not edited (issue #35), so this ADR is the record. When it is accepted, the
  Status of ADR 0015 gets one line that points here.
- **Related**: `docs/desktop-gui.md` (Delivery), `docs/release-process.md`.

## Context

The desktop app is packaged and tried out by one CI job, `delivery`. It starts when a pull
request is approved. Before it builds, `scripts/verify-desktop-stage-b.ps1` asks GitHub for
three reviews: two that opened unit 078 in August 2026, and the approval at hand.

The job cannot pass on any new pull request, for two independent reasons:

1. **The two old reviews are looked up under the number of the new pull request.** They
   belong to #3, which is merged. GitHub answers 404 for any other number.
2. **Eight dependency files must be identical to those of the second review.** Four are
   not any more: `package.json`, `apps/desktop/package.json`, `pyproject.toml` and
   `uv.lock`. The changes are a capture command, two corrected script paths, project
   metadata, test settings, and the extras `docker` and `all`. The packaged app takes
   neither extra.

The last packaged run that passed is of 2026-08-19. Nobody saw the fault, because the job
is skipped, not failed, on a pull request without an approval.

The two old reviews had one purpose: to let a person accept the build tool and the
dependency files before any code of unit 078 was written. That is done.

## Decision

- **D1 — One approval.** The verifier needs one review: the approval that started the job,
  on that pull request, for that exact commit.
- **D2 — Who may approve does not change.** The reviewer is the expected approver of the
  repository variable, a person and not a bot, and an owner, member or collaborator. It is
  not the author, unless `LOOPPLANE_DESKTOP_ALLOW_SELF_APPROVAL` is exactly `true`.
- **D3 — The dependency files come from the approved commit.** They are no longer compared
  with August 2026. The approval covers them with everything else in the commit. A file
  that is missing, or is not a plain file of mode 100644, still stops the job, and so does
  a lock file inside `apps/web` or `apps/desktop`.
- **D4 — What happens after the check does not change.** The source is written from the
  Git objects of the approved commit, each with its hash checked, and is read-only. The
  build runs without any GitHub token. The packaged extras are the same six. PyInstaller
  comes only from its hashed lock. The job uploads nothing.
- **D5 — The old steps go.** The modes `bootstrap` and `final`, the comparison of the two
  old trees, and the four variables `LOOPPLANE_DESKTOP_BOOTSTRAP_*` and
  `LOOPPLANE_DESKTOP_FINAL_*` are removed. The descriptor names one review and its
  `schema_version` becomes 2. The two build scripts read it and still refuse one that names
  no review or no commit. It is written and read within one run, so nothing old has to be
  read. The inventory file next to it keeps its version.
- **D6 — A release needs a green `delivery` run** when it changes a path that the
  `desktop` workflow watches. That is nearly every release, because the package holds
  `src/`. `docs/release-process.md` changes in two places: the release commit goes to
  `main` through a pull request, as it has been done, and not by a push; and a step before
  the tag asks for the approval on that pull request and the green run for its last commit.

## Options considered

- **Look the old reviews up under #3, and accept the dependency files again when they
  change.** Keeps a separate review of dependencies. Rejected: it needs one more approval
  now and one after each change to the eight files, also when only a script name changed.
- **A second workflow that packages by hand, without an approval.** Rejected: it packages
  code that nobody accepted, which ADR 0015 rules out, and leaves the broken job in place.
- **Only repair the lookup.** Rejected: the second reason still stops the job.

## Consequences

- One approval on any pull request is enough for a packaged run. The last one took about
  ten minutes.
- A dependency change no longer has a stop of its own. The reviewer has to look for it. The
  page of a release pull request does not show it, because it was merged earlier. This
  command does, and `docs/desktop-gui.md` will name it:
  `git diff <last release> HEAD -- package.json package-lock.json pyproject.toml uv.lock "apps/*/package.json" "packages/*/package.json" apps/desktop/sidecar/pyinstaller-build-windows-py312.txt`
- A pull request can change the verifier and the workflow themselves, and the job runs
  the changed ones. This is so today as well. The approval has to cover them, and the
  token of the job can only read.
- Who the approver is now rests on the repository variable alone. Before, the two old
  reviews had to be by the same account.
- The packaged app was not tried for more than four months of changes. The first run may
  show other faults. Each needs its own fix.

## Not covered

- **Does the packaged app load the SDK of a provider?** The packaged run uses a scripted
  model, so it does not show that the SDK is in the package, or that it loads in the
  background (#94). A check that needs no key and no network is possible. It is a
  follow-up of its own.
- Signing, an installer for download, and other systems than Windows x64.

## Verification

- The self-tests of the verifier and of the two build scripts: accepted with one approval;
  refused for a comment, another reviewer, a bot, the author, another commit, a missing
  dependency file and a lock file inside an app. Each refusal is shown by the function that
  the real run calls, given a made-up review. Some of today's cases only compare two
  constants; those do not count.
- The contract tests in `tests/contract/test_desktop_delivery_gate.py`, with their copy of
  the rules, and `apps/desktop/electron/__tests__/packaging.test.ts`, which today asks for
  the four old variables.
- A real `delivery` run on the pull request that carries the change. Until it is green, the
  change is not done.
- `code-reviewer` and `architecture-reviewer` on the finished change.

## Rollback

Revert the change. The job then fails on every new pull request again, as it does today.
Keep the values of the four old variables until the first green run.
