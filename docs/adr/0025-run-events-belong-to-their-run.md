# ADR 0025: A run's events and outcome belong to that run

- **Status**: **Accepted** (2026-12-22) — the maintainer approved the direction
  (deliver each session only its own events) before any code changed, and then
  accepted this record.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: Amends the wording of ADR **0009** D4, ADR
  **0013** D1 and ADR **0020** D1, which describe the per-host gate as "no
  concurrent runs on one host". The gate itself and their decisions stay.
- **Related**: Constitution **I** and **IV** (boundaries), **VI** (event bus),
  **X** (tests and rollback); boundary rules **G2**, **G3**, **G6**. Issue
  **#48**.

## Context

One host admits one session or run at a time (`LoopPlaneHost._active`). The web
host releases the host as soon as a person stops or closes a session. The run
itself can take longer to end, because a tool that waits in a worker thread
cannot be interrupted. During that time a second session can open, so two runs
work on one host even though only one session holds it.

The host has one event sink, wired in at assembly. It used to know only "the
consumer bound now" and kept one set of outcome fields. A run that ended after
its release therefore delivered to, and wrote the outcome of, whichever session
was bound at that moment.

## Decision

- **D1 — An event belongs to the run that emitted it.** The consumer, the
  approval relay and the outcome fields are looked up from that run, never from
  what is bound now. An event emitted outside a run goes to the bound session
  only if the session id matches, and otherwise to no consumer.
- **D2 — Release silences a session, not its run.** After release, the consumer
  and the relay get nothing more. The run still records its own termination
  reason and turn count, so its submit returns a correct outcome.
- **D3 — The gate covers the session that holds the host, not every run still
  ending.** `_active` admits one holder at a time, as before. Only the current
  holder's release opens it; a late or repeated release does nothing.
- **D4 — The run is carried in a context variable, private to `host/sink.py`.**
  Tasks and worker threads started inside a run inherit it. The controller, the
  loop, the gateway and the event schema do not change.
- **D5 — Observability still receives every event.**

ADR 0009 D4 rejected concurrent runs because per-run state could race. For the
short overlap described here that state is already separate for different
sessions: the controller keys sessions by a random id and each has its own
broker, cancellation, budget and history; tool state is keyed by session id;
scoped adapters are keyed by principal. The sink was the exception.

## Alternatives rejected

- **Wait for the old run before releasing the host.** The desktop does this for
  its single user. On a shared host one stuck tool would block everybody.
- **Make the per-principal pool the default.** It separates people, but not two
  sessions of the same person.
- **Look up the consumer by session id alone.** A session can be resumed while
  its old run still works; both runs then have the same id.
- **Pass the run through `controller.drive`, or give each session its own sink
  at creation.** No ambient state, but it puts a host concept on the
  controller's interface.

## Consequences

- **Emission must stay in the run's own tasks.** Code that emits from a raw
  thread or an executor loses the context variable. Its event then goes to the
  bound session if the id matches, and is dropped otherwise.
- **Resume notices of an unbound session** no longer appear in the stream of
  whichever session is bound. Observability gets them.
- **`consumer_failures` lists one run's failures.** It used to add up over the
  submits of a session. A failure on an event outside a run is still isolated
  but is not listed.
- **The stopped session still does not see its own ending** (#48).
- **Rollback.** Reverting the change is enough; nothing stored changes.

Accepted limits, all older than this change:

- **Resuming a session while its old run still works.** Events and termination
  fields stay apart, but the controller replaces the session under the same id.
  The old outcome's `history` is then the resumed one, `submit`, `cancel` and
  answers on the old handle reach the resumed session, so the old run can no
  longer be cancelled, and both runs append checkpoint records with overlapping
  sequence numbers. All of it stays within one session. The likely remedy is to
  refuse such a resume.
- **Closing without cancelling.** A run that asks for approval after such a
  release waits until it is cancelled. The web host always cancels first.
  *Update 2026-12-23 (#133): no longer so. Closing a session now counts as the
  reviewer leaving, so such a request is denied and an open one is settled,
  except for an old run whose session was resumed (the first limit above).*
- **Runs that are still ending are not counted.** Pool and admission limits
  count open sessions, so they do not bound these runs. A released `Session`
  handle can also still start a run, whose events then reach no consumer.
