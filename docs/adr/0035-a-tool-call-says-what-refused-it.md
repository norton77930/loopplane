# ADR 0035: A tool call says what refused it

- **Status**: **Proposed**. Only the maintainer accepts it.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It adds one optional field to
  `tool-call-completed` in 001's `runtime-events.md`. Units already Verified are
  not edited (issue #35), so this ADR is the record.
- **Related**: Constitution **IV** (boundary clarity), **VI** (event bus),
  **VII** (public-safe failures), **X** (tests and rollback). ADR **0026** (the
  same pattern for the end of a run), ADR **0032** (the approval model's
  refusals). Issue **#42**.

## Context

A refused call ends with the category `policy-denial` and a reason text. A
permission rule, plan mode, a hook and a host's own policy all end that way, so a
collapsed row could only say "failed" and the terminal "it was not allowed".

The runtime's own refusals are fixed sentences, and a client can recognize them. A
hook or a host's policy writes its reason in its own words. Those cannot be told
apart, and showing them on the row could show text that a host did not mean for it.

## Decision

- **D1 — An optional `denied_by`.** `tool-call-completed` gains `denied_by`, one
  value from a closed list (`ToolDeniedBy`, in `loopplane.events`), or null. The
  schema version stays 1.

  | Value | Meaning |
  |---|---|
  | `hook` | A `before_tool_use` hook refused the call |
  | `policy` | The decide stage refused the call without asking anyone |

  `policy` covers a permission rule, plan mode, network access, a host's own
  policy, and a refusal remembered from earlier in the session. Null means that
  something else refused the call or that it is not known: a person or the approval
  model answered an ask, nobody was there to ask, no folder is bound, or the tool
  refused at a cap of its own. A replayed or older event has null too.
- **D2 — An unknown value reads as null.** A newer writer may know more values. The
  event is still read, as with `cause` in ADR 0026.
- **D3 — On the event, not in the checkpoint.** The checkpoint stores the error that
  the model also gets, and its shape does not change. After a conversation is
  reopened, a runtime sentence is still recognized and keeps its words. A refusal by
  a hook or by a host's own policy then reads "Not allowed".
- **D4 — Clients use their own words.** What a client says beside a refused call is a
  short phrase of its own, never the text of a hook or a host. The CLI (`cli/tool_outcome.py`), the shared
  package (`failureCause.ts`) and the desktop (`reasons.ts`) compare the reason with
  the runtime's fixed sentences. The shared package compares denials only inside
  `policy-denial`, and other sentences only with the category, and where that is not
  enough the tool, that the runtime uses. So an external tool's text gets no phrase.
  The reason of a hook is not read when `denied_by` is `hook`.
- **D5 — A stop is not "nobody was there".** The runtime writes `reviewer
  disconnected` when the reviewer leaves and when a run is stopped while it waits for
  an answer. The web's phrase is true for both: "Ended before it was answered". The
  desktop says that the call was cancelled. The CLI keeps "nobody was there" for an
  answer from elsewhere; its own interrupt already reads as cancelled.
- **D6 — A worktree cap is not worded as a limit.** The other caps (subagent,
  background task, schedule, swarm, message) are `policy-denial`. The worktree cap is
  a `validation` error, so it is worded as one.

## Options considered

- **A new error category.** Rejected: an older reader does not know it and drops the
  whole event.
- **A field on the error itself.** Rejected: the error is also stored in the
  checkpoint and given to the model, so both would change.
- **Only the data that exists.** Rejected: the text of a hook and the text of a
  host's policy look the same.

## Consequences

- Stored events without the field load as before. An older reader ignores it.
- The same refusal can read differently live and after reopening (D3).
- The fixed refusal sentences are now read by three clients. Who rewords one changes
  the clients and the samples in the same change.
- A new value needs words in the CLI and in the shared package; until then it reads
  as a plain refusal.

## Verification

- Contract: each value round-trips, an older event loads, an unknown value loads as
  null.
- `tests/contract/test_desktop_reason_fixture.py` runs each refusal through the real
  gateway and compares it with two sample files, `runtime-reasons.json` and
  `runtime-denials.json`. A reworded sentence turns it red. The same samples carry
  the cause that `failureCause.ts` must read, and the CLI's phrase is checked against
  that cause. The CLI words an answered ask from `approval-resolved`, so those
  samples are not part of the comparison.
- The rows in both languages, live and from the records.

## Rollback

Remove the field and the phrases. Stored events that hold a value still load, because
readers ignore unknown fields. `ToolDeniedBy` and `denied_by` become public API once
released, so rollback is free only before that.
