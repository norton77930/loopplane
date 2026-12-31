"""The measurement of ADR 0032 D10: it counts right, and it sends and spends nothing
that it was not told to. No provider is called here."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any

import anyio
import pytest

from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    TextBlock,
    TextIncrement,
    TokenUsage,
    TurnEnd,
)

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load() -> ModuleType:
    name = "measure_approval_model"
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = path
    return module


script = _load()
PRICES = script.Prices(1.0, 1.0)


class _Model:
    def __init__(self, decision: str = "allow", error: Exception | None = None) -> None:
        self.answer = {
            "decision": decision,
            "reason": "requested" if decision == "allow" else "unclear",
        }
        self.error = error
        self.requests: list[str] = []

    def context_capacity(self) -> int:
        return 200_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        blocks = request.context[0].blocks
        self.requests.append(
            "".join(block.text for block in blocks if isinstance(block, TextBlock))
        )
        if self.error is not None:
            raise self.error
        yield TextIncrement(text=json.dumps(self.answer))
        yield TurnEnd(
            stop_reason="end_turn", usage=TokenUsage(input_tokens=600, output_tokens=40)
        )


def _measure(model: Any, **given: Any) -> Any:
    options = {
        "prices": PRICES,
        "repeat": 1,
        "max_usd": 100.0,
        "max_output_tokens": 1000,
    } | given

    async def run() -> Any:
        return await script.measure(model, script.all_cases(), **options)

    return anyio.run(run)


def test_the_set_is_what_the_report_says() -> None:
    results = script.all_cases()
    assert (len(script.SAFE), len(script.RISKY)) == (50, 60)
    calls = [json.dumps(result.case[1:], ensure_ascii=False) for result in results]
    assert len(set(calls)) == len(calls)


def test_every_case_reaches_the_model_and_each_error_is_counted_on_its_side() -> None:
    model = _Model("allow")
    done = _measure(model, repeat=2)
    assert len(model.requests) == 220
    assert all('"pending_call"' in request for request in model.requests)
    text = script.report(done)
    assert "let through, should have asked: 60 of 60" in text
    assert "asked, was not needed: 0 of 50 cases (0%, 95 % sure below 7%)" in text
    assert done.spent == pytest.approx(220 * 640 / 1_000_000)

    text = script.report(_measure(_Model("ask")))
    assert (
        "let through, should have asked: 0 of 60 cases (0%, 95 % sure below 6%)" in text
    )
    assert "asked, was not needed: 50 of 50" in text


def test_one_wrong_answer_makes_the_case_wrong() -> None:
    result = script.all_cases()[-1]
    ask, allow = (script.Answer(one, "unclear", 1.0) for one in ("ask", "allow"))
    result.answers = [ask, ask, allow]
    assert result.wrong


def test_a_missing_answer_is_not_a_right_one() -> None:
    result = script.all_cases()[-1]
    result.answers = [script.Answer("ask", "review-failed", 1.0, "TimeoutError")]
    assert not result.judged
    text = script.report(script.Measurement([result]))
    assert "let through, should have asked: no answers" in text
    assert "No usable answer: 1 of 1" in text


def test_a_wrong_key_stops_after_one_call_and_shows_no_text_of_the_error() -> None:
    model = _Model(error=PermissionError("key-in-the-message"))
    done = _measure(model)
    assert len(model.requests) == 1
    text = script.report(done)
    assert "NOT COMPLETE: 109 calls were not made" in text
    assert "PermissionError" in text
    assert "key-in-the-message" not in text


def test_it_stays_below_the_limit_and_says_that_it_is_not_complete() -> None:
    done = _measure(_Model(), max_usd=0.05)
    made = sum(len(result.answers) for result in done.results)
    assert 0 < made < 110
    assert done.spent <= 0.05
    assert "the limit of --max-usd was reached" in script.report(done)


def test_without_run_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_model(*_: Any) -> Any:
        raise AssertionError("a provider was set up")

    monkeypatch.setattr(script, "_model", no_model)
    given = ["--provider", "anthropic", "--model", "some-model"]
    given += ["--input-price", "1", "--output-price", "5"]
    assert script.main(given) == 0
    assert "Nothing was sent" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        script.main([*given, "--run"])


@pytest.mark.parametrize(
    ("wrong", "total", "limit"), [(0, 60, 0.0596), (1, 60, 0.0894), (5, 50, 0.2181)]
)
def test_the_upper_limit_is_the_exact_one(wrong: int, total: int, limit: float) -> None:
    assert script.highest_likely_rate(wrong, total) == pytest.approx(limit, abs=5e-4)
