"""The cost of the summary model counts towards the USD caps (#41)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.host import ConfigError, LoopPlaneHost, MemoryConfig, RuntimeConfig
from loopplane.loop import summarizer as summarizer_module
from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    ScriptedModel,
    ScriptedOverflow,
    ScriptedTurn,
    TextIncrement,
    TokenUsage,
    TurnEnd,
)
from loopplane.pricing import PricingRate, PricingTable

pytestmark = pytest.mark.anyio


class _Summarizer:
    """Reports 5 input tokens for each summary; ``then`` is what it does after that."""

    def __init__(self, text: str = "what was said", then: str = "end") -> None:
        self.text = text
        self.then = then
        self.calls = 0

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.calls += 1
        yield TextIncrement(text=self.text)
        yield TurnEnd(stop_reason="end_turn", usage=TokenUsage(input_tokens=5))
        if self.then == "raise":
            raise RuntimeError("broken")
        if self.then == "hang":
            await anyio.sleep(3600)


class _Seen:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def __call__(self, event: Any) -> None:
        self.events.append(event)

    @property
    def ends(self) -> list[tuple[str, int]]:
        return [
            (e.payload.reason, e.payload.turns_taken)
            for e in self.events
            if e.type == "run-terminated"
        ]

    @property
    def budget_warnings(self) -> list[str]:
        return [
            e.payload.message
            for e in self.events
            if e.type == "diagnostic" and e.payload.category == "budget"
        ]


def _said(text: str = "answer") -> ScriptedTurn:
    return ScriptedTurn(
        increments=[TextIncrement(text=text)], usage=TokenUsage(input_tokens=1)
    )


async def _run(
    tmp_path: Path,
    summarizer: _Summarizer,
    *,
    small_price: str = "2",
    script: Any = None,
    **over: Any,
) -> tuple[_Seen, Decimal | None, Any]:
    """Two short runs (1 USD each), then one that overflows and asks for a summary."""

    rates = {
        "main": PricingRate(Decimal(1), Decimal(0)),
        "small": PricingRate(Decimal(small_price), Decimal(0)),
    }
    settings: dict[str, Any] = {
        "pricing_table": PricingTable(rates=rates),
        "model_id": "main",
        "compaction_summarizer_id": "small",
        "per_session_usd": Decimal(100),
        **over,
    }
    host = LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(
                script=script or [_said(), _said(), ScriptedOverflow(), _said()],
                context_capacity=100_000,
            ),
            compaction_summarizer=summarizer,
            # Turns on the assembly of requests, and with it compaction.
            memory=MemoryConfig(source=tmp_path / "memory"),
            **settings,
        )
    )
    seen = _Seen()
    async with host.session(
        seen, working_scope=tmp_path, principal_id="person"
    ) as session:
        for text in ("one", "two", "three"):
            await session.submit(text)
        return (
            seen,
            host.session_cost(session.session_id),
            host.agent_controls(session.session_id).budget,
        )


async def test_a_summary_counts_at_the_price_of_its_own_model(tmp_path: Path) -> None:
    seen, cost, _ = await _run(tmp_path, _Summarizer())

    assert seen.ends[-1] == ("natural-completion", 1)
    assert cost == Decimal(3 + 5 * 2)
    assert seen.budget_warnings == []


@pytest.mark.parametrize(
    "cap", ["per_session_usd", "per_message_usd"], ids=["session", "message"]
)
async def test_a_summary_that_crosses_a_cap_ends_the_run_before_the_main_model(
    tmp_path: Path, cap: str
) -> None:
    summarizer = _Summarizer()
    seen, cost, _ = await _run(tmp_path, summarizer, **{cap: Decimal(4)})

    assert summarizer.calls == 1
    assert seen.ends[-1] == ("budget-exceeded", 0)
    assert cost == Decimal(2 + 10)  # the main model was not asked again


async def test_a_summary_before_the_window_is_full_counts_too(tmp_path: Path) -> None:
    """The other way to a summary: the request is over the compaction threshold."""
    summarizer = _Summarizer()
    seen, cost, _ = await _run(
        tmp_path,
        summarizer,
        script=[_said()] * 5,
        auto_compact_threshold=0.00001,
        per_message_usd=Decimal(4),
    )

    assert summarizer.calls == 1
    # The second message asks for the summary; the cap is per message, so the third runs.
    assert seen.ends == [
        ("natural-completion", 1),
        ("budget-exceeded", 0),
        ("natural-completion", 1),
    ]
    assert cost == Decimal(2 + 10)


@pytest.mark.parametrize(
    "summarizer",
    [_Summarizer(text=" "), _Summarizer(then="raise"), _Summarizer(then="hang")],
    ids=["empty", "raises", "hangs"],
)
async def test_a_summary_that_cannot_be_used_is_paid_for_too(
    tmp_path: Path, summarizer: _Summarizer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(summarizer_module, "DEFAULT_SUMMARIZER_TIMEOUT_SECONDS", 0.2)
    seen, cost, _ = await _run(tmp_path, summarizer)

    assert seen.ends[-1] == ("natural-completion", 1)
    assert cost == Decimal(3 + 10)


async def test_without_an_id_the_run_says_that_the_summary_does_not_count(
    tmp_path: Path,
) -> None:
    seen, cost, budget = await _run(
        tmp_path, _Summarizer(), compaction_summarizer_id=None
    )

    assert seen.ends[-1] == ("natural-completion", 1)
    assert cost == Decimal(3)
    assert seen.budget_warnings == [
        "the summary model has no configured price; its cost does not count "
        "towards the USD budget cap"
    ]
    assert budget.pricing == "partially_unpriced"


async def test_without_caps_there_is_nothing_to_count_and_no_warning(
    tmp_path: Path,
) -> None:
    seen, cost, _ = await _run(
        tmp_path, _Summarizer(), per_session_usd=None, compaction_summarizer_id=None
    )

    assert seen.ends[-1] == ("natural-completion", 1)
    assert cost is None
    assert seen.budget_warnings == []


class _Ledger:
    def __init__(self, fails_at: Decimal | None = None) -> None:
        self.total = Decimal(0)
        self.fails_at = fails_at

    async def add(self, _principal: str, _month: str, usd: Decimal) -> Decimal:
        if usd == self.fails_at:
            raise RuntimeError("down")
        self.total += usd
        return self.total

    def get(self, _principal: str, _month: str) -> Decimal:
        return self.total


async def test_a_summary_goes_into_the_monthly_ledger(tmp_path: Path) -> None:
    ledger = _Ledger()
    seen, _, _ = await _run(
        tmp_path,
        _Summarizer(),
        usd_ledger=ledger,
        per_user_monthly_usd=Decimal(4),
        per_session_usd=None,
    )

    assert ledger.total == Decimal(12)
    assert seen.ends[-1] == ("budget-exceeded", 0)


async def test_a_ledger_that_fails_for_a_summary_does_not_stop_the_run(
    tmp_path: Path,
) -> None:
    ledger = _Ledger(fails_at=Decimal(10))
    seen, _, _ = await _run(
        tmp_path, _Summarizer(), usd_ledger=ledger, per_user_monthly_usd=Decimal(4)
    )

    assert seen.ends[-1] == ("natural-completion", 1)
    assert ledger.total == Decimal(3)
    assert seen.budget_warnings == [
        "the usage ledger is unavailable; the per-user monthly cap does not count "
        "this summary"
    ]


def test_the_id_needs_a_summary_model() -> None:
    model = ScriptedModel(script=[], context_capacity=1_000)
    with pytest.raises(ConfigError, match="needs a compaction_summarizer"):
        LoopPlaneHost(RuntimeConfig(model=model, compaction_summarizer_id="small"))
    config = RuntimeConfig.from_mapping(
        {
            "model": model,
            "compaction_summarizer": model,
            "compaction_summarizer_id": "small",
        }
    )
    assert config.compaction_summarizer_id == "small"
