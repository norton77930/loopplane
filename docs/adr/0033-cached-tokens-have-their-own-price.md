# ADR 0033: Cached tokens are counted, and may have their own price

- **Status**: **Accepted** (2027-01-01) by the maintainer.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It extends the cost formula of unit 053, which
  ADR **0005** (caps) and ADR **0010** (monthly ledger) use.
- **Related**: issue #41; unit 040 (Anthropic prompt caching); Constitution **X**
  (default-preserving).

## Context

The cost of a turn is `input × input rate + output × output rate`. The caps, the monthly
ledger and the cost shown to the user all use it. Four facts make it wrong when a provider
caches the prompt:

1. **Anthropic's cache writes are never recorded.** The adapter reads `input_tokens` and
   `cache_read_input_tokens`. It drops `cache_creation_input_tokens`.
2. **Anthropic's cache reads are recorded, but cost nothing.** They are in `cached_tokens`,
   and the formula does not use that field.
3. **`input_tokens` has two meanings.** Anthropic leaves cached tokens out of it. OpenAI and
   Gemini include them. So for OpenAI and Gemini a cached turn is counted at the full input
   price, which is too much.
4. **Anthropic caching is on by default** (`AnthropicConfig.prompt_caching`).

LoopPlane marks two places for Anthropic: the last tool, and the first message once there is a
second one. The rest of the conversation is not cached and is counted correctly.

Provider usage numbers were replayed through today's adapter and price table, without a model
call. The prices are the list prices of Claude Opus 5.6 per million tokens on 2027-01-01:
input 4, five-minute write 5, read 0.20, output 20 USD. The conversation has 8,000 tokens of
tools and system prompt, a first message of 5,000, about 2,000 more per turn and 500 of output.
The cache is assumed to stay warm.

| After | Cost counted, as a share of the cost billed |
|---|---|
| 2 turns | 42% |
| 5 turns | 67% |
| 20 turns | 94% |

The error is mostly the write at the start. It comes back each time the cache expires. Many
short conversations are therefore counted worst. With 30,000 tokens written in one turn and
little else, the share is 6%.

The direction matters: a cap for Anthropic allows more spending than it says.

## Decision

- **D1: One new number, `cache_write_tokens`.** `TokenUsage` gets it, with 0 as its default.
  The Anthropic adapter fills it from `cache_creation_input_tokens`. LoopPlane asks only for
  the five-minute cache, so writes are not split by how long they last. The other adapters
  leave it at 0 until their field for it has been checked.
- **D2: One meaning of `input_tokens`: everything that was sent.** `cached_tokens` and
  `cache_write_tokens` are parts of it. OpenAI and Gemini already report it this way. The
  Anthropic adapter adds the three numbers up.
- **D3: `PricingRate` gets two optional rates**, `cache_read_rate` and `cache_write_rate`. The
  cost becomes:

  ```text
  ordinary = input − cached − written        (never below 0)
  cost     = ordinary × input rate
           + cached   × cache read rate      (input rate when none is given)
           + written  × cache write rate     (input rate when none is given)
           + output   × output rate
  ```

  LoopPlane still ships no prices, and it guesses no discount. Providers do not share one: on
  Anthropic a read costs between 0.025 and 0.1 of the input price, depending on the model.
- **D4: The check before a turn stays careful.** It does not know what will be cached. It
  counts all estimated input at the higher of the input rate and the cache write rate.
- **D5: What was already spent is not recomputed.** Ledger totals and stored events keep their
  numbers. The missing writes cannot be found again, because they were never stored. An old
  event without the new field reads as 0.
- **D6: The change is announced.** The CHANGELOG and the cost guide say that Anthropic input
  counts go up, that caps are reached sooner, and that a host should add the two rates.

## What a host sees that changes nothing

| Provider | Today | With D1–D3, and no new rates |
|---|---|---|
| Anthropic | Too low | Reads too high, writes 20% too low |
| OpenAI, Gemini | Reads too high | The same as today |
| Any, without caching | Correct | The same as today |

With both rates given, all three are correct for the cases above.

## Consequences

- The caps hold for Anthropic. A user with a cap reaches it earlier than before.
- `usage` in `turn-completed` gets one more field, and `input_tokens` changes for Anthropic.
  Clients that add `cached_tokens` to `input_tokens` themselves would count twice.
- `input_tokens` becomes the size of the request for each provider. The "how full is the
  context" display of issue #81 can use it.

## Alternatives considered

- **Leave cached tokens out of `input_tokens` everywhere.** The formula would be simpler, and
  Anthropic would not change. But a host without the new rates would then count reads as free
  on all providers, not only on one.
- **Default discounts in LoopPlane.** They differ per model and change over time. A wrong one
  would again make a cap allow too much.
- **Turn Anthropic caching off by default.** The numbers would be right, and each user would
  pay more. A host can already do this for itself.

## Open questions

- **Prices that depend on the prompt's length** (Claude Haiku 5.5 above 100,000 tokens) do not
  fit one rate per model. They are not part of this decision.
- **Newer OpenAI models charge for cache writes**, and Gemini 4 is announced to do so from
  2027-01-12. Which field reports them has to be checked first.
- **Gemini's thinking tokens** are reported apart from its output tokens, and the formula does
  not use them. Whether they are missing from the cost has not been checked.

## Verification when built

- The replay above as a test: counted cost equals billed cost once both rates are given.
- One recorded usage example per provider, with the same meaning of `input_tokens`.
- A test that fails today: a cap that Anthropic cache writes alone exceed.
- `code-reviewer` and `architecture-reviewer`, because a public type and the meaning of a
  public field change.
