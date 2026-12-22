# ADR 0026: A run says why it ended

- **Status**: **Accepted** (2026-12-22) — the maintainer accepted it as drafted,
  before any code changed. D1, D3, D4, D7 and Rollback were revised in review,
  before release.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It adds one optional field to
  `run-terminated` in 001's `runtime-events.md`. Units already Verified are not
  edited (issue #35), so this ADR is the record.
- **Related**: Constitution **IV** (boundary clarity), **VI** (event bus),
  **VII** (public-safe failures), **X** (tests and rollback). ADR **0005** (the
  last addition to this event). Issues **#37**, **#38**, **#64**, and item 3 of
  **#81**.

## Context

A run ends with one of five reasons. Three things are lost on the way there:

1. **Provider failures.** An adapter turns every provider error into
   `ModelProviderError` with only the class name. The loop catches `Exception`
   and ends with `unrecoverable-error`. A rejected key, a busy provider and a
   lost connection therefore read the same on every surface.
2. **A conversation that is too long.** The loop does know this case
   (`ContextOverflowError`), but ends with the same `unrecoverable-error`.
3. **A cut or declined reply.** The provider's `stop_reason` is on
   `turn-completed`, in each provider's own words. Nothing reads it, so the run
   ends as `natural-completion`.

New reasons would break the desktop app: its main process accepts exactly the
five it knows (`RUN_OUTCOME_REASONS`) and treats another one as an invalid
message. The audit and the engineering controller also branch on the reason.

## Decision

- **D1 — An optional `cause`.** `run-terminated` gains `cause`, one code from a
  closed list (`RunEndCause`, in `loopplane.events`), or null. The five reasons
  and their meaning do not change, and the schema version stays 1.

  | Cause | With reason | Meaning |
  |---|---|---|
  | `auth-rejected` | `unrecoverable-error` | The provider refused the key or its permission |
  | `model-not-found` | `unrecoverable-error` | The provider does not know the model |
  | `rate-limited` | `unrecoverable-error` | Too many requests; waiting helps |
  | `provider-unavailable` | `unrecoverable-error` | The provider is overloaded or failed on its side |
  | `connection-failed` | `unrecoverable-error` | No answer: network, DNS or timeout |
  | `billing` | `unrecoverable-error` | No credit or quota left |
  | `context-too-long` | `unrecoverable-error` or `natural-completion` | The conversation no longer fits the model, or the context window filled up during the reply |
  | `output-limit` | `natural-completion` | The last reply was cut at the output limit |
  | `declined` | `natural-completion` | The model or its safety filter declined to answer |
  | `prompt-blocked` | `cancelled` | A hook blocked the message before the model saw it |

  Null means the reason says everything, or the cause is not known. A turn limit
  and a spending limit need no cause: their reasons already name them.
- **D2 — Codes only, never provider text.** The event carries no provider
  message, status, model id or key fragment. Each surface owns its sentence and
  its next step, in both languages.
- **D3 — The adapter classifies.** `loopplane.model.boundary` gains an exception
  that carries a cause, `ModelFailure`, and `ModelProviderError` extends it, so
  the loop imports no adapter. Its causes are the six provider failures in the
  table (`ModelFailureCause`); the loop ends a run with no cause when a model
  sets any other value. An adapter reads the provider's error type first and the
  HTTP status second, because an error in the middle of a stream arrives with
  status 200. It matches on message text only where the provider gives nothing
  else, as the overflow check does today. Whatever it does not recognize has no
  cause; it never guesses. A 403 or 404 without a recognized error name has
  none, because a moderation refusal or a wrong base URL answers with those too.
  `api_error` is also a catch-all name in compatible APIs, so beside a 4xx status
  the status decides.
- **D4 — `TurnEnd` says how the reply finished.** An optional field
  (`TurnFinish`) with `output-limit`, `declined` or `context-too-long` is set by
  the adapter. `context-too-long` is a reply cut because the context window
  filled up (Anthropic's `model_context_window_exceeded`): asking the model to
  carry on would hit the full window again. The raw `stop_reason` stays as it is.
  Only the last turn of a run sets the run's cause.
- **D5 — A model outside this repository keeps working.** A host's own
  `ModelBoundary` that raises any other exception ends the run as today, with no
  cause.
- **D6 — `loopplane run` reports failure in its exit code.** It returns 1 when
  the run did not end with `natural-completion`, or ended with a cause. Today it
  returns 0 always. **This changes behavior for scripts** and goes in the
  changelog as such.
- **D7 — How the surfaces show it.** The CLI prints a sentence after the run
  line, and one when the turn limit is used up. The web and desktop apps use the
  ending card's existing cause line; a reply cut at the output limit or by a full
  context window takes the "limited" look instead of "completed", and a blocked
  message takes the "failed" look, because "stopped" says that the person stopped
  it. A cause the app does not know falls back to today's text.

## Options considered

- **New termination reasons.** Rejected: an older desktop main process rejects
  them, and every place that branches on the reason would need a decision.
- **A `diagnostic` event with a sentence.** Rejected: the web app does not draw
  diagnostics (#46), a sentence cannot be translated, and free text is where a
  provider's message could leak.
- **Let each surface read `stop_reason`.** Rejected: three surfaces would each
  know the words of three providers, and it covers only cut and declined replies.

## Consequences

- Stored events without the field load as before. An older reader ignores it.
- The durable termination record does not store the cause, so the audit view
  shows the reason alone. A reopened conversation shows no ending, as today.
- If the desktop app misses the ending event and falls back to
  `runtime.outcome`, it shows the general text, because that message does not
  carry the cause.
- Providers change their errors. A new one shows today's general text until an
  adapter learns it.
- Not covered: showing the provider SDK's retries, context use as a percentage
  (#81 item 1), tool failures (#42) and drawing diagnostics (#46).

## Verification

- Each adapter: one test per cause from a fake provider error, including an
  error in mid-stream; one unknown error that yields no cause; and a check that
  a marker placed in the provider's message appears in no event.
- Loop: overflow with and without compaction, cut, declined, hook-blocked, and a
  foreign exception.
- An old saved conversation loads; the desktop main process accepts the event.
- CLI exit codes. The web and desktop endings are captured in both languages.

## Rollback

Remove the field and the wording. Stored events that hold a cause still load,
because readers ignore unknown fields. `ModelFailure`, the cause types,
`RunOutcome.cause` and the exit code become public API once released, so
rollback is free only before that.
