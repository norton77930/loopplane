"""Server-side pricing tests (spec 053). Offline + deterministic; exact decimals."""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from types import SimpleNamespace

import pytest

from loopplane.adapters.anthropic.mapping import AnthropicStreamDecoder
from loopplane.model.boundary import TokenUsage, TurnEnd
from loopplane.pricing import PricingRate, PricingTable


def _table() -> PricingTable:
    return PricingTable(
        rates={"m1": PricingRate(Decimal("0.000003"), Decimal("0.000015"))}
    )


def test_cost_is_exact_for_a_priced_model() -> None:
    cost = _table().cost(TokenUsage(input_tokens=1000, output_tokens=500), "m1")
    assert cost == Decimal("0.000003") * 1000 + Decimal("0.000015") * 500
    assert cost == Decimal("0.0105")


def test_cost_is_exact_decimal_no_float_drift() -> None:
    # Large counts + fractional per-token rates: exact decimal, no float error.
    usage = TokenUsage(input_tokens=1_234_567, output_tokens=7_654_321)
    table = PricingTable(
        rates={"m": PricingRate(Decimal("0.0000011"), Decimal("0.0000022"))}
    )
    cost = table.cost(usage, "m")
    assert cost == (Decimal("0.0000011") * 1_234_567 + Decimal("0.0000022") * 7_654_321)
    assert isinstance(cost, Decimal)


def test_unknown_model_returns_none() -> None:
    assert _table().cost(TokenUsage(input_tokens=10, output_tokens=10), "nope") is None


def test_zero_usage_is_zero() -> None:
    assert _table().cost(TokenUsage(), "m1") == Decimal("0")


def test_zero_rates_is_zero() -> None:
    table = PricingTable(rates={"m": PricingRate(Decimal("0"), Decimal("0"))})
    cost = table.cost(TokenUsage(input_tokens=100, output_tokens=100), "m")
    assert cost == Decimal("0")


def test_value_objects_are_immutable() -> None:
    rate = PricingRate(Decimal("1"), Decimal("2"))
    with pytest.raises(dataclasses.FrozenInstanceError):
        rate.input_rate = Decimal("9")
    with pytest.raises(dataclasses.FrozenInstanceError):
        _table().rates = {}


def test_reasoning_tokens_are_not_priced() -> None:
    usage = TokenUsage(input_tokens=3, output_tokens=4, reasoning_tokens=99)
    table = PricingTable(rates={"m": PricingRate(Decimal("2"), Decimal("5"))})
    assert table.cost(usage, "m") == Decimal("3") * 2 + Decimal("4") * 5  # 26


# --- cached tokens (ADR 0033) ------------------------------------------------

# Claude Opus 5.6 list prices on 2027-01-01, USD per token: input 4, five-minute
# cache write 5, cache read 0.20 and output 20 per million.
_INPUT = Decimal("0.000004")
_WRITE = Decimal("0.000005")
_READ = Decimal("0.0000002")
_OUTPUT = Decimal("0.000020")
_WITH_CACHE_RATES = PricingRate(
    _INPUT, _OUTPUT, cache_read_rate=_READ, cache_write_rate=_WRITE
)


def _warm_cache_conversation(turns: int) -> list[tuple[int, int, int, int]]:
    """Per turn, what Anthropic reports: (input, cache read, cache write, output).

    8,000 tokens of tools and system prompt, a first message of 5,000, about 2,000
    more per turn and 500 of output. The first message is marked for the cache once
    there is a second one.
    """

    usage = [(5_000, 0, 8_000, 500), (2_000, 8_000, 5_000, 500)]
    usage += [(2_000 * (turn - 1), 13_000, 0, 500) for turn in range(3, turns + 1)]
    return usage[:turns]


def _decoded(input_tokens: int, read: int, written: int, output: int) -> TokenUsage:
    ns = SimpleNamespace
    decoder = AnthropicStreamDecoder()
    decoder.feed(
        ns(
            type="message_start",
            message=ns(
                usage=ns(
                    input_tokens=input_tokens,
                    cache_read_input_tokens=read,
                    cache_creation_input_tokens=written,
                )
            ),
        )
    )
    decoder.feed(
        ns(
            type="message_delta",
            delta=ns(stop_reason="end_turn"),
            usage=ns(output_tokens=output),
        )
    )
    end = decoder.feed(ns(type="message_stop"))[-1]
    assert isinstance(end, TurnEnd)
    return end.usage


def _counted(rate: PricingRate, turns: int) -> Decimal:
    table = PricingTable(rates={"m": rate})
    total = Decimal(0)
    for numbers in _warm_cache_conversation(turns):
        cost = table.cost(_decoded(*numbers), "m")
        assert cost is not None
        total += cost
    return total


@pytest.mark.parametrize(
    ("turns", "billed"),
    [(2, "0.1146"), (5, "0.2244"), (20, "1.8534")],
)
def test_counted_cost_equals_billed_cost_with_both_cache_rates(
    turns: int, billed: str
) -> None:
    by_the_provider = sum(
        (
            input_tokens * _INPUT + read * _READ + written * _WRITE + output * _OUTPUT
            for input_tokens, read, written, output in _warm_cache_conversation(turns)
        ),
        Decimal(0),
    )
    assert by_the_provider == Decimal(billed)

    assert _counted(_WITH_CACHE_RATES, turns) == Decimal(billed)


def test_without_cache_rates_all_that_was_sent_costs_the_input_rate() -> None:
    # Sent over 5 turns: 13,000 + 15,000 + 17,000 + 19,000 + 21,000; output 2,500.
    assert _counted(PricingRate(_INPUT, _OUTPUT), 5) == (
        85_000 * _INPUT + 2_500 * _OUTPUT
    )


def test_a_cache_rate_of_zero_is_a_price_not_a_missing_one() -> None:
    table = PricingTable(
        rates={
            "m": PricingRate(
                Decimal("2"),
                Decimal("5"),
                cache_read_rate=Decimal(0),
                cache_write_rate=Decimal(0),
            )
        }
    )
    usage = TokenUsage(
        input_tokens=10, output_tokens=1, cached_tokens=4, cache_write_tokens=3
    )

    assert table.cost(usage, "m") == Decimal("11")  # 3 ordinary x 2 + 1 x 5


def test_ordinary_input_is_never_below_zero() -> None:
    table = PricingTable(
        rates={
            "m": PricingRate(
                Decimal("2"),
                Decimal("5"),
                cache_read_rate=Decimal("1"),
                cache_write_rate=Decimal("3"),
            )
        }
    )
    usage = TokenUsage(input_tokens=5, cached_tokens=4, cache_write_tokens=3)

    assert table.cost(usage, "m") == Decimal("13")  # 4 x 1 + 3 x 3


@pytest.mark.parametrize(
    "rate", [PricingRate(_INPUT, _OUTPUT), _WITH_CACHE_RATES], ids=["two", "four"]
)
def test_a_turn_without_caching_costs_what_it_did(rate: PricingRate) -> None:
    table = PricingTable(rates={"m": rate})

    assert table.cost(_decoded(1_000, 0, 0, 500), "m") == Decimal("0.014")
