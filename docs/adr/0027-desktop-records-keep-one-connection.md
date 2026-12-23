# ADR 0027: Desktop records keep one connection open

- **Status**: **Accepted** (2026-12-23) — the maintainer accepted it, with D2 and D7,
  which change what existing contracts promise. No product code had changed.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: supersedes none. It narrows "survives a crash"
  in 021's `checkpoint-store.md` and ADR 0015 D9 (by D2), and "creates/mutates no
  files" at start-up in 078's `backup-and-restore.md` and ADR 0015 D5 and D13
  (by D7). Verified units are not edited (issue #35), so this ADR is the record.
- **Related**: Constitution **IV** (boundary clarity), **X** (tests and
  rollback). ADR **0008** (the `CheckpointStore` Protocol stays as it is), ADR
  **0015** (the desktop boundary). 095 **SC-005**. Issues **#134**,
  **#144** (to be fixed first).

## Context

The desktop app writes every message, tool result and run ending to a SQLite
file. For each record it opens the file, writes, commits and closes it again.
That causes two problems.

1. **A wait after Stop.** Five records are written between Stop and the next
   answer. Each commit waits until the disk confirms the data several times, and
   on the measured machine the disk sometimes takes over a second for that. While
   it waits, the whole sidecar stands still. 095 SC-005 allows two seconds from
   Stop to the next answer. A test for it fails now and then (#134), and in a
   captured failure 2.50 of the 2.67 seconds were these five commits.
2. **The app may not start after a hard end.** If the sidecar is killed during a
   commit, SQLite can leave a journal beside the file and then needs to write once
   to undo the unfinished change. The start-up check opens the file read-only,
   cannot do that, and the sidecar exits with code 2. It stays that way on every
   start until something else opens the file for writing.

Measured on one Windows machine (NTFS), with the desktop's own store and storage
check. Linux and the CI machines were not measured, and what makes the disk slow
is not known. Each of the 412 rounds is the five writes between Stop and the next
answer:

| How the records are written | Median | 99 % within | Slowest | Rounds over 1 s | Over 2 s |
|---|---|---|---|---|---|
| Today: 5 commits, a new connection each | 294 ms | 1892 ms | 2933 ms | 20 | 4 |
| Today with 3 commits | 177 ms | 1592 ms | 2077 ms | 7 | 1 |
| One open connection, WAL, waiting for the disk | 44 ms | 797 ms | 1783 ms | 3 | 0 |
| One open connection, WAL, **not** waiting (D3) | 26 ms | 65 ms | 145 ms | 0 | 0 |

A process that writes without a pause was killed at 23 random moments. Today's
store left a file that the start-up check cannot read 10 times; WAL never did.
Neither lost a record that `append` had confirmed. A desktop user writes far less
often, so for them the chance is much smaller, but nothing in the app repairs it.

## Decision

- **D1 — Only the desktop's store changes.** Host assembly turns the new mode on
  for a SQLite store with a storage authority. Only the desktop app has one, and
  the app gives what D3 needs: one process (the profile lock) and a host that is
  closed at the end. Every other host, with the file, SQLite or Postgres backend,
  stays as it is. An embedder that supplies its own storage authority accepts D2 to D5.
  A child host (a spawned agent) opens the file for each operation, because nobody
  closes it.
- **D2 — What "survives a crash" means here.** When `append` returns, the record
  survives the end of the app or the sidecar at any moment, for any reason. After
  a power failure or a crash of the operating system, the last messages of a
  conversation may be missing; what came before them is there. This adds no new case
  in which the app does not start. The default file store does not wait for the disk
  either, and neither does `write_file`. For the desktop this is **less than today's
  promise**.
- **D3 — One open connection, and a wait only where it matters.** The store opens
  the file once, on first use, in SQLite's write-ahead mode (`journal_mode=WAL`),
  and keeps the connection. An ordinary record does not wait for the disk
  (`synchronous=NORMAL`). A write that another file depends on does wait (`FULL`):
  creating or changing a conversation's entry (its name, star or context), deleting a
  conversation, and a record that points to a separately stored result (a replacement
  decision, or a tool result with an artifact reference). Without this rule the start-up
  check refuses the profile after a power failure, because projects and stored
  results name records that are gone. If the switch to WAL fails, the store keeps
  the old mode and waits every time. The check of the storage folder runs before
  each operation, as today. Writes stay on the event loop's thread, so no two of
  them can meet.
- **D4 — A failed write leaves no trace.** After any SQLite error the store rolls
  back and closes the connection, reports the error as today, and opens again on
  the next use. Otherwise one failure would hold a lock for the rest of the run.
- **D5 — The host closes the store.** `SqliteCheckpointStore` gains `close()`. The
  Protocol does not (ADR 0008). `LoopPlaneHost.aclose()` calls it before it releases
  the storage authority, even when an earlier step failed, because Windows cannot
  move or delete a folder that holds an open file, and a restore does both. It can
  be called again, because a failed `aclose()` is repeated. Closing puts the file
  back into the old mode, so between two runs of the app it is a single ordinary
  file, as today. If only that switch fails, the connection is closed all the same
  and it is not an error; D7 finishes it. Any other failure is reported as the other
  steps report theirs.
- **D6 — A backup is always an ordinary file.** A copy of a file in WAL mode is
  marked as WAL too, and even a read-only look at it leaves two extra files. The
  backup and restore checks refuse any extra file. So the copy is switched back
  to the old mode before it is closed.
- **D7 — Start-up repairs before it checks.** After it holds the profile lock, and
  before it decides about an interrupted restore, the sidecar calls a new step in
  `loopplane.host` (it may not open the database itself). The step looks at
  `generation-storage/<id>/checkpoints.sqlite3` of every generation. If a journal or
  a log lies beside the file, or the file is still marked as WAL, it opens the file
  once for writing and puts it back into the old mode. SQLite finishes or undoes the
  interrupted write on the way. The step never touches the published copy under
  `generations/<id>/` and skips staging folders. If it cannot repair a file (a link,
  an unusual file, any error), it leaves the file alone and start-up goes on, so the
  step itself never stops the app from starting. All checks run after it, unchanged,
  and still change nothing.

## Options considered

- **Raise the limit or retry in the test.** Rejected: the wait is real, and a
  person meets it.
- **WAL that always waits for the disk.** It keeps today's promise and needs no rule
  for which write waits. Rejected, because the disk's slow moments then still reach
  the person. 3 of 412 rounds took over a second, and one of 330 in an earlier run
  took 2.4 seconds, so the test would still fail now and then, but far less often.
- **Never wait.** The first draft of this ADR. Rejected in review: with a simulated
  power failure the app did not start again in three of three cases.
- **Keep the connection but not WAL.** In an earlier run 7 to 16 of 330 rounds took
  over a second, by journal mode, against 45 today and 3 with WAL that waits. It
  also keeps problem 2.
- **Write in another thread.** The sidecar would answer other requests during the
  wait, but the person still waits as long, and two threads would share one
  connection.
- **Fewer commits.** Three instead of five help in proportion and leave the slow
  moments. It also needs a change across the recorder and the loop.
- **The file store on the desktop.** Rejected: backup, restore and the start-up
  check are built on one SQLite file, and existing profiles would need a migration.
- **WAL for every SQLite host.** Rejected for now: those hosts may share a file
  between processes, and nothing tells an embedder to close a host.

## Consequences

- After a power failure the conversation can be missing its last messages while a
  file that the agent wrote is there, or the other way round.
- Creating, changing or deleting a conversation and storing a large result can still
  meet a slow moment of the disk. So can one ordinary record in about 390, when
  SQLite moves its log into the main file.
- While the app runs, `checkpoints.sqlite3-wal` and `-shm` lie beside the
  database, and after a hard end they stay until the next start. Copying only the
  main file by hand at that moment loses the newest records.
- An earlier release can open the file. After a hard end its backups fail until
  this release has started once.
- WAL does not work on a network drive. On Windows the app refuses one when it
  creates the storage folder. On Linux and macOS nothing checks this.
- SQLite before 3.51.3 (except 3.50.7 and 3.44.6) has a rare bug that can damage a
  WAL database when two connections write at the same instant. One writing thread in
  one process rules that out. Whoever moves writes to another thread, or turns on
  child hosts in the desktop, has to look at this again.
- If the database file is deleted while the app runs on Linux or macOS, the app
  does not notice until the next start. Today the next write starts a new file.
- Not covered: start-up also refuses a profile whose stored result files and
  records do not match, and stays that way. Today this happens (1) after a tool
  result over 64 KiB, because the check does not know that kind of reference, so one
  large file read by the agent is enough; and (2) when a result file is there
  without its record, or is missing or empty, which a hard end or a power failure
  between the two writes can cause. A power failure can also bring back an old project
  list that names a deleted conversation, because `profile.json` is replaced without
  waiting for the disk. This ADR changes none of these. Issue #144 covers the result
  files and is fixed first; the project list has no fix yet.

## Verification

Tried with a prototype of D1 to D7 that is loaded only into the tests (Windows). It
did not try a failed switch to WAL (D3) or D7's rules for files it cannot repair:

- The desktop, backup, restore, start-up and checkpoint tests pass.
- In the SC-005 test the slowest gap is 32–62 ms, against 734–1078 ms today (three
  runs each).
- A simulated power failure, which keeps every other file and only the part of the
  log that a write waited for: the app starts with a conversation in a project,
  with a stored result, and after a deletion.
- A kill while a second restore closes the old host, and a journal left by today's
  code: the app starts.

The implementation still has to show:

- The same as tests in the repository, and on Linux: backup while the store's
  connection is open, with a record that is still only in the log, and restore with
  and without a rollback. macOS is not a packaged target and is not covered.
- Start-up goes on when D7 meets a link, a leftover staging folder or a file it
  cannot open, and D7 leaves the published copy unchanged.
- The random kills, now with a full start each time and no confirmed record missing.
- A failed commit is followed by a successful one, a failed switch to WAL keeps the
  old mode, and a revoked storage authority is noticed by the next operation.
- The shared checkpoint contract suite also runs against a store in the new mode. A
  host without a storage authority runs the same statements as before.

## Rollback

Remove D3 to D5 and keep D6 and D7. The file needs no conversion: a clean close or
D7 puts it back into the old mode.
