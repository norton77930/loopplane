# ADR 0028: The desktop starts when result files and records differ

- **Status**: **Proposed** (2026-12-23) — the pull request that carries it also carries
  the code. Merging that pull request accepts it.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It narrows one check in **ADR 0015** (D5 and
  D13) and in these texts of unit 078: `backup-and-restore.md` §10 and §12,
  `desktop-profile-workspace-and-audit.md` (the active generation) and `data-model.md`
  (the active-generation pointer). All say that start-up validates the current
  "artifact consistency". D5 also narrows that word for a restore (§9 and §10).
  Verified units are not edited (issue #35), so this ADR is the record.
- **Related**: Constitution **IV** (runtime boundaries) and **X** (testable evolution).
  Issue **#144**. ADR **0027** (what a power failure can lose).

## Context

The app keeps a large tool result as two files next to the conversation records: the
text and a small description of it. A record names them. There are two kinds:

1. **A shortened result.** All results together exceeded their budget, so a
   replacement decision moved one of them to a file.
2. **A large output.** One output alone was over 64 KiB, so the tool gateway stored it
   and the tool result itself names the file.

At start-up the app compares files with records and refuses to start when they differ.
Two things are wrong with that:

- The check, and the backup with it, knew only the first kind. After one `read_file`
  over 64 KiB, or a large command output or web page, the desktop did not start again
  and could not make a backup.
- Files and records can also differ for reasons the user cannot help: the app was
  ended while a tool still ran, another program held the database, an MCP connection
  broke, or the power failed before the file reached the disk. The refusal had no way
  out except deleting files by hand.

The running app does not need the two to match. With files missing, cut short, empty or
left over, a conversation still lists, opens, continues, forks and can be deleted; only
the full text of that one result is lost. No document gives a reason for the refusal at
start-up other than consistency: the texts of unit 078 exclude an attacker who can
rewrite the profile.

## Decision

- **D1 — Both kinds of record count.** Start-up, backup, archive validation and restore
  read the file names from replacement decisions and from tool results. This is what
  the contract already says ("referenced by exported checkpoint data").
- **D2 — Storage in use may differ from its records.** For the folder the app works in
  (`generation-storage/<id>`), start-up accepts a result file that is missing, left
  over, empty, cut short or wrongly described. It no longer reads these files. The
  checks of the current and the previous profile around a restore use the same rule.
- **D3 — What start-up still refuses.** A damaged database or profile, a wrong receipt,
  proof or pointer, a results folder that is a link, and anything in it that is a link,
  a folder, or a file that does not end in `.txt` or `.meta.json`. Those can lead reads
  and deletes outside the profile; a missing result cannot. In a restored profile it also
  still refuses any difference in the published copy (`generations/<id>`), which the app
  never writes to (D4).
- **D4 — An exact copy stays exact.** An archive, a restored copy before and after it is
  published, and the working copy while it is made from it are checked as strictly as
  before. Once published, the working copy is storage in use. The caller of the probe
  says which rule applies (`runtime_storage_in_use`); without it the strict one holds.
  `DesktopRuntimeStorageInitializer.validate` is only for storage in use and always
  applies D2.
- **D5 — One exception for old archives.** Versions 0.5.0 and 0.6.0 did not know the
  second kind. A profile whose files were deleted by hand to get the app going could be
  backed up and restored there. So an exact copy may have a record of the second kind
  with neither file. Refusing it would lock profiles that start today.
- **D6 — The receipt describes files.** Its `artifact_state` is "initialized" when the
  published copy holds at least one result file, not when a record names one. The value
  is compared again at every start, so the old meaning would lock the profiles of D5.
- **D7 — A backup does not change its rule.** It still fails when a result file is
  missing, damaged or without a record (ADR 0015 D12), now for both kinds.
- **D8 — Nothing is deleted or repaired.** A left-over file stays until its conversation
  is deleted.

## Options considered

- **Only count the second kind.** Rejected: it repairs the common case and leaves every
  other difference as a dead end. It would also lock the profiles of D5.
- **Relax every check.** Rejected: a restore would then accept a damaged copy and make
  it the profile.
- **Clean up at start-up.** Rejected here: it deletes data the app cannot explain, and
  start-up does not need it.
- **Let a backup leave out what does not match, and say so.** Not decided. It changes a
  rule the contract states on purpose. See the consequences.

## Consequences

- A profile that was refused for this reason starts again without any step by the user.
- Start-up is silent about a difference. The first sign is a backup that fails, and its
  message does not name the conversation. Deleting that conversation makes the backup
  work. On Windows a delete can fail within about two seconds after the files were
  written; a second try works. A better message, or D7's open option, needs its own
  decision.
- One case has no way out inside the app: a tool finished writing after its conversation
  was deleted, and the app ended before it could erase that file. The app now starts, but
  every backup fails until someone deletes the file by hand.
- A profile whose large-result files were deleted by hand could be backed up by 0.6.0.
  Now the backup fails until that conversation is deleted.
- The archive format and its version do not change, but 0.6.0 and older refuse an
  archive that holds a large output, and a profile restored from one. They change
  nothing when they refuse.
- A profile that a failed second restore already locked is not repaired.
- An older project list after a power failure (ADR 0027, "Not covered") still stops the
  start-up.

## Verification

- The real start-up path after an output over 64 KiB, then a backup, a restore and two
  more starts.
- Start-up with each kind of difference, for both kinds of record, in a first profile and
  in a restored one; and the refusals of D3.
- The strict checks of D4 and D7 refuse as before; D5 with an archive made by 0.6.0.
- The real sidecar program for the cases in issue #144.

## Rollback

Restore the comparison in the start-up check. Profiles with a difference are refused
again, as before; no file needs a conversion. D1, D5 and D6 should stay: without D1 an
ordinary large output stops the app from starting, and with D1 alone the profiles of D5
do not start.
