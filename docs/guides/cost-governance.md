# Cost governance

**Covered units:** 040, 041, 042, 053, 055, 062, 063, 064, 068.

How LoopPlane keeps token spend visible, bounded, and cheap. This guide is navigational:
[`../capabilities.md`](../capabilities.md) and [`../api-reference.md`](../api-reference.md)
are the authorities — where they disagree with this page, they win.

The arc has three layers, and you can adopt them independently:

1. **Spend less** — prompt caching and history compaction (040–042).
2. **Know what it costs** — a pricing table and queryable spend (053, 064).
3. **Refuse to overspend** — USD caps, a durable ledger, and a pre-turn guard
   (055, 062, 063, 068).

Budget enforcement, pricing, ledger wiring, and earlier compaction thresholds are opt-in.
One deliberate exception is Anthropic prompt caching: `AnthropicConfig.prompt_caching`
defaults to `True`; setting it to `False` restores the pre-caching request shape. The
runtime ships **no prices**: rates are host-supplied, because only the host knows its
contract.

## Spend less

### Prompt caching (040)

For Anthropic, cache breakpoints are placed on the stable prefix of the request, so the
unchanging part of a conversation is not re-billed at full rate every turn. It is a
provider-level optimization inside the adapter — no change to the loop or the event
stream.

### Auto-compaction (041, 042)

The context assembler already compacted history when it had to. Unit 041 made that
proactive and configurable through `RuntimeConfig.auto_compact_threshold`: a fraction of
the context window at which history is compacted before the model complains. `None` (the
default) compacts at the full window. The size is an estimate of what is sent: text, tool
calls and tool results count, an image or a document counts as a small fixed cost.

The newest four messages are always kept as they are, and so is the newest message a person
wrote, so a long run does not lose the message that started it. A task given in an older
message is shortened like the rest: say it again when an answer such as "yes" starts a long
run. When large tool results in the kept messages fill most of the limit, every further
tool turn can compact again to drop one older result. When the kept messages alone are over
the model's window, the run ends with `context-too-long`.

Unit 042 adds an optional `RuntimeConfig.compaction_summarizer` — a second, cheaper
`ModelBoundary` used only to summarize during compaction. It is a **fail-safe overlay**:
if the summarizer errors, compaction falls back to the deterministic path. Its summary is
kept beside the short excerpts of the earliest messages, and a later summary replaces it.
Unset means no extra model call.

A summary is one more model request, and its cost counts towards the same USD caps. Give the
model's id in `pricing_table` as `RuntimeConfig.compaction_summarizer_id`. Without the id or a
price it does not count, and a warning says so. The caps are checked again after a summary, so
one that crosses a cap ends the run before the main model is asked. A summary that is cut off
before the provider reports its usage cannot be counted.

Each compaction is announced with an `info` diagnostic, category `compaction`, whose text
starts with `compacted earlier messages` and gives sizes only. The terminal prints it, and
the web and desktop apps show it as a notice, once per run.

## Know what it costs

### Pricing (053)

`loopplane.pricing` is a pure function of usage and rates: `PricingTable` maps a model id
to a `PricingRate` (exact `Decimal` input/output rates), and `cost()` returns the exact USD
cost — or `None` for a model with no price. It never guesses and never raises. Supply it
through `RuntimeConfig.pricing_table` (with `model_id` naming the model in use).

### Cached tokens (ADR 0033)

In the usage of a turn, `input_tokens` is everything that was sent. `cached_tokens` (read
from the provider's cache) and `cache_write_tokens` (written to it) are parts of it. A
provider charges other prices for these two, so `PricingRate` takes two optional rates:

```python
from decimal import Decimal

from loopplane.pricing import PricingRate

million = Decimal(1_000_000)
rate = PricingRate(  # example prices in USD; take yours from your provider
    input_rate=Decimal("4") / million,
    output_rate=Decimal("20") / million,
    cache_read_rate=Decimal("0.20") / million,
    cache_write_rate=Decimal("5") / million,
)
```

Without a rate, those tokens cost the input rate. LoopPlane guesses no discount. If you use
Anthropic, where caching is on by default, add both rates: without them cache reads are
counted too high, and cache writes that cost more than plain input are counted too low.

After the upgrade to this version, the input counts of Anthropic go up and USD caps are
reached sooner, because cached tokens were left out before. If you wrote your own model
adapter, its `input_tokens` must include `cached_tokens` and `cache_write_tokens`; otherwise
the cost comes out too low.

Only the Anthropic adapter reports cache writes so far. Prices that depend on the length of
the prompt do not fit one rate per model. What was spent before this change is not computed
again.

### Queryable spend (064)

Once pricing is wired, accumulated spend is readable rather than merely enforced:

- `GET /v1/sessions/{id}/cost` — this session's USD.
- `GET /v1/cost/monthly` — this principal's month-to-date USD.
- Host-side passthroughs `session_cost` and `monthly_spend` for embedders.

Both routes are owner-scoped and read-only: a caller sees only their own spend.

## Refuse to overspend

### Per-message and per-session caps (055)

`UsdBudgetCaps` carries `per_message_usd` and `per_session_usd` (each `None` = that
dimension is off). When a cap is exceeded the run terminates with the existing
`budget-exceeded` reason — no new event or record schema was introduced (ADR 0005).

A cap is checked after a turn, so the turn that crosses it runs to its end. Once the
per-session or the monthly cap is crossed, the next message ends with the same reason
before the model is asked. The message stays in the conversation.

The per-session cap counts from each time a conversation is opened. Opening an old one again
starts it at zero (ADR 0029); the monthly cap goes on.

### Child runs (ADR 0034)

Subagents, background tasks, schedules and swarm members count towards the caps of the run that
started them, at any depth. They get no caps of their own. So with child runs the caps are
reached sooner, and the cost of the session includes them.

- A child run counts towards the message that started it, also when it goes on working after that
  message has ended. The message that runs by then is not charged. The session total and the
  monthly total go up as usual.
- Once a cap is crossed, the parent and all its child runs stop: each after the turn it is in, and
  a child run that has not started yet does not ask the model. So the caps can be passed by one
  turn of each run that is at work.
- **A schedule that repeats is paid for by the message that created it.** Once its runs have used
  up `per_message_usd`, each later run ends before it asks the model and is recorded as failed.
  If you need long schedules, use the session cap or the monthly cap instead.
- A child run that crosses a cap with its last answer is reported as not completed, and its answer
  is lost.
- The warnings of a child run are not shown. A child run without a price, or a ledger that fails
  for one, shows in the budget state of the conversation.

Runs that a host starts with a `Coordinator` have no parent run. Each keeps a budget of its own.

### The durable USD ledger (062)

Enforcing a *monthly* cap requires memory across sessions and processes. `loopplane.ledger`
provides a `UsdLedger` keyed by `(principal, month)` with three backends —
`FileUsdLedger`, `SqliteUsdLedger`, `PostgresUsdLedger`. The Postgres backend is the only
cross-process-atomic option (it uses an atomic upsert-returning); pick it when more than
one worker records spend (ADR 0010).

The ledger is deliberately **separate from checkpointing**: it is an atomic counter, not
session state.

### Per-user monthly caps (063)

`per_user_monthly_usd` plus a `usd_ledger` folds the ledger total into the same enforcement
path, reusing the `budget-exceeded` reason. It **fails open**: if the ledger is
unavailable, or does not answer within five seconds before a run or after a turn, the run
proceeds rather than being blocked by an infrastructure outage, and a warning says so. Decide
whether that trade-off is right for you before relying on it as a hard financial control.

Stop gives a write to the ledger that is under way one more second. A write that was given up can
still land later, and it is never repeated, so nothing is counted twice. The cost of the turn stays
in the totals of the message and the session in any case. If you wrote your own `UsdLedger`, its
`add` has to end when it is cancelled: with a worker thread, use `abandon_on_cancel=True`.

### The pre-turn guard (068)

Caps above stop a run *after* an expensive turn. The pre-turn guard estimates the cost of a
turn *before* the model call — request tokens plus a configurable output bound
(`RuntimeConfig.pre_turn_max_output_tokens`) — and refuses a turn that would likely exceed
a cap. Default-off and fail-open, reusing the same `budget-exceeded` reason (ADR 0014,
extending ADR 0005). It uses the same size estimate as auto-compaction, so tool results
count. It cannot know what will be cached, so it counts all of that input at the higher of
the input rate and the cache write rate (ADR 0033).

## What the browser sees

Cost is enforced in the runtime, never in the client. The web surface exposes exact
session/monthly USD to the owner and, for posture, an **enum-only** snapshot
(`BudgetPostureSnapshot`: `within` / `near` / `exceeded` / `disabled` / `unknown`). Raw
caps and rates never reach the browser. See [Web UI product](web-ui-product.md).

## A worked configuration

```text
pricing_table       -> your rates, keyed by model id      (053)
model_id            -> the model you are billing against  (053)
per_message_usd     -> a small per-turn ceiling           (055)
per_session_usd     -> a session ceiling                  (055)
usd_ledger          -> Sqlite locally, Postgres for many workers (062)
per_user_monthly_usd-> the monthly ceiling per principal  (063)
pre_turn_max_output_tokens -> your worst-case output size (068)
auto_compact_threshold     -> e.g. compact before the window fills (041)
```

Leave any line out and that dimension is simply off.

## Limits worth knowing

- There is **no metering or invoicing layer** — spend is queryable, not billable
  ([`../capabilities.md`](../capabilities.md#scope-boundaries-out-of-scope--deferred)).
- Costs are only as good as the rates you supply; an unpriced model yields `None`, and
  posture reports `unpriced` rather than pretending.
- The per-session cap does not hold a person back for long: stopping a conversation and opening
  it again restarts it. Use the monthly cap to limit what a person can spend.
- Monthly enforcement is per **principal**, so it depends on authenticated principals —
  see [Platform & deployment](platform-and-deployment.md).

## Where to go next

- [Platform & deployment](platform-and-deployment.md) — principals, pooling, and quotas.
- [Agent tools & permissions](agent-tools-and-permissions.md) — the decide stage that
  budget policies participate in.
- [`../api-reference.md`](../api-reference.md) — the exact public names and signatures.
