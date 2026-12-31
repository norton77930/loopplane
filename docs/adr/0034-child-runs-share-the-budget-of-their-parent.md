# ADR 0034: Child runs share the budget of the run that started them

- **Status**: **Proposed** (2027-01-01). Nothing is built.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It extends ADR **0005** (caps) and ADR **0010**
  (monthly ledger) to child runs.
- **Related**: issue #41; units 043 (subagents), 048 (background tasks), 049 (schedules), 050
  (swarm members) and 090 (fan-out cap); ADR **0032** D8 and ADR **0033**; Constitution **X**
  (default-preserving).

## Context

An agent can start other agents: with `spawn_subagent`, as a background task, on a schedule or
as a swarm member. Each child gets a host of its own, and with it a budget of its own that
starts at zero. It also gets no `principal_id`. So what a child spends is

- not in the message total or the session total of the run that started it,
- not in the monthly ledger, and
- not in the cost that the user sees.

Measured with scripted models. All three caps were 10 USD, and the parent started five
subagents that cost 9 USD each:

| | USD |
|---|---|
| Spent | 47 |
| In the session cost and in the ledger | 2 |

No cap ended anything, because no single run crossed one.

Only hosts that turn child runs on and also set a USD cap are affected. Child runs are off by
default.

## Decision

- **D1: One account per conversation, shared by its child runs.** A child adds its cost to the
  totals of the run that started it, at any depth. It is handed down the way the fan-out
  counter of unit 090 is. The caps are the same for all of them: a child gets no cap of its own.
- **D2: The message total belongs to the message that started the child.** Background tasks,
  schedules and swarm members can outlive that message. What they spend later still counts
  towards it, and not towards the message that is running by then. The session total and the
  monthly total go up as usual.
- **D3: A crossed cap stops the whole family.** Each run checks the shared totals after its own
  turn, as today, and before its first turn. For a child, that first check includes the message
  total. The parent already checks its caps after its tools have run, so it does not ask its
  model again. The reason stays `budget-exceeded`. No new event is added.
- **D4: The account is shared, not the identity.** A child still gets no `principal_id`. With
  one, it would need a place of its own at the platform-fairness gate while its parent holds
  one. With one place per principal, the gate would refuse every child.
- **D5: What cannot be priced or recorded stays as it is.** A model without a price is not
  counted, and a ledger that fails refuses nobody (ADR 0005 D4, ADR 0010 D9). The events of a
  child are not shown to the user, and neither are its warnings. The budget state of the
  conversation does show it: as partly unpriced, or as not available.
- **D6: The change is announced.** The CHANGELOG and the cost guide say that caps are reached
  sooner when child runs are on, and that the cost shown to the user goes up.

Without a cap there is no account, and nothing changes.

## Consequences

- The caps hold for a conversation with all its child runs. They can still be passed by one
  turn of each run that is at work at that moment, because a cost is known only after a turn.
- **A schedule that repeats ends up without a budget.** All its runs count towards the message
  that created it. Once they have used up `per_message_usd`, each later run is refused before
  it asks the model, and is recorded as failed. See the first open question.
- A child that crosses a cap with its last answer is reported as not completed, and its answer
  is lost. The parent would stop at that point anyway.
- A child that is stopped in the middle of a turn has spent something that no provider has
  reported yet. That part is not counted, as in any run that is stopped.
- The functions that build a child host and the supervisors' `create` and `dispatch` get one
  more optional argument. A host that wrote its own supervisor has to accept it.

## Alternatives considered

- **Charge the parent when the child has ended.** This is a smaller change. But nothing stops a
  child while it runs beyond a fresh cap of its own, and a background task is charged late.
- **Give the child the `principal_id`.** Then the monthly ledger would be right, but not the
  message and session totals, and the fairness gate could refuse the child (D4).
- **A separate cap for child runs.** One more number to set, and the caps that exist would still
  not mean what they say.
- **Only say it in the guide.** The caps would go on allowing more than they say.

## Open questions

- **Which cap should a repeating schedule have?** As decided here, the message that created it
  pays for all its runs. The other way is to give each run a message total of its own, so that
  only the session cap and the monthly cap end the schedule. A host without either would then
  have no limit on it. The first way is proposed because it cannot overspend.
- **Orchestration started by the host** (`Coordinator`, unit 013) has no parent run and is not
  part of this decision. Each of its runs keeps its own budget.

## Verification when built

- The measurement above as a test: the parent stops at the cap, and the session cost and the
  ledger hold everything that was spent.
- The same for a background task, a schedule and a swarm member, and for a child of a child.
- A background task that spends while a later message runs: the later message is not charged.
- With a fairness gate of one place per principal, a parent and its child both finish.
- Without a cap, the events and the costs are the same as before.
- `code-reviewer` and `architecture-reviewer`, because runs at work at the same time share
  state and an exposed interface gets a new argument.
