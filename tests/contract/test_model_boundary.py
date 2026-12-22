"""Contract tests for the model boundary (contracts/model-boundary.md).

Asserts that the scripted substitute yields normalized increments in order,
reports usage on turn end, answers the context-capacity query, signals
context overflow distinctly, and surfaces other failures to the caller.
"""

from __future__ import annotations

import pytest

from loopplane.model.boundary import (
    ContextOverflowError,
    GenerationLimits,
    Message,
    ModelBoundary,
    ModelFailure,
    ModelRequest,
    ReasoningIncrement,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    TurnEnd,
)
from loopplane.model.content import TextBlock
from loopplane.model.scripted import (
    ScriptedFailure,
    ScriptedModel,
    ScriptedOverflow,
    ScriptedTurn,
)

pytestmark = pytest.mark.anyio


def _request() -> ModelRequest:
    return ModelRequest(
        context=[Message(role="user", blocks=[TextBlock(text="do the thing")])],
        tools=[],
        limits=GenerationLimits(),
    )


async def _collect(model: ScriptedModel) -> list[object]:
    return [increment async for increment in model.stream_turn(_request())]


async def test_scripted_turn_yields_normalized_increments_in_order() -> None:
    usage = TokenUsage(
        input_tokens=7, output_tokens=3, cached_tokens=0, reasoning_tokens=1
    )
    model = ScriptedModel(
        script=[
            ScriptedTurn(
                increments=[
                    ReasoningIncrement(text="let me think"),
                    TextIncrement(text="working on it"),
                    ToolCallRequest(
                        call_id="call-1", tool_name="echo", input={"text": "hi"}
                    ),
                ],
                stop_reason="tool-use",
                usage=usage,
            )
        ],
        context_capacity=8000,
    )

    increments = await _collect(model)

    assert [type(i) for i in increments] == [
        ReasoningIncrement,
        TextIncrement,
        ToolCallRequest,
        TurnEnd,
    ]
    reasoning, text, call, end = increments
    assert (
        isinstance(reasoning, ReasoningIncrement) and reasoning.text == "let me think"
    )
    assert isinstance(text, TextIncrement) and text.text == "working on it"
    assert isinstance(call, ToolCallRequest)
    assert (call.call_id, call.tool_name, call.input) == (
        "call-1",
        "echo",
        {"text": "hi"},
    )
    assert isinstance(end, TurnEnd)


async def test_turn_end_carries_stop_reason_and_full_usage() -> None:
    usage = TokenUsage(
        input_tokens=11, output_tokens=4, cached_tokens=2, reasoning_tokens=3
    )
    model = ScriptedModel(
        script=[ScriptedTurn(increments=[TextIncrement(text="ok")], usage=usage)],
        context_capacity=8000,
    )

    *_, end = await _collect(model)

    assert isinstance(end, TurnEnd)
    assert end.stop_reason == "end-turn"
    assert end.usage.input_tokens == 11
    assert end.usage.output_tokens == 4
    assert end.usage.cached_tokens == 2
    assert end.usage.reasoning_tokens == 3


async def test_consecutive_calls_consume_the_script_in_order() -> None:
    model = ScriptedModel(
        script=[
            ScriptedTurn(increments=[TextIncrement(text="first")]),
            ScriptedTurn(increments=[TextIncrement(text="second")]),
        ],
        context_capacity=8000,
    )

    first = await _collect(model)
    second = await _collect(model)

    assert isinstance(first[0], TextIncrement) and first[0].text == "first"
    assert isinstance(second[0], TextIncrement) and second[0].text == "second"


def test_context_capacity_answers_the_configured_value() -> None:
    model = ScriptedModel(script=[], context_capacity=1234)
    assert model.context_capacity() == 1234


async def test_context_overflow_is_a_distinct_signal() -> None:
    model = ScriptedModel(script=[ScriptedOverflow()], context_capacity=10)

    with pytest.raises(ContextOverflowError):
        await _collect(model)


async def test_other_failures_surface_to_the_caller() -> None:
    boom = RuntimeError("scripted model failure")
    model = ScriptedModel(script=[ScriptedFailure(error=boom)], context_capacity=8000)

    with pytest.raises(RuntimeError) as excinfo:
        await _collect(model)
    assert excinfo.value is boom


def test_overflow_error_is_not_a_generic_failure_alias() -> None:
    assert not issubclass(ContextOverflowError, RuntimeError)


def test_scripted_substitute_satisfies_the_boundary_protocol() -> None:
    model = ScriptedModel(script=[], context_capacity=1)
    assert isinstance(model, ModelBoundary)


def test_a_model_failure_names_no_cause_unless_given_one() -> None:
    """ADR 0026 D3: the exception a model raises to say why it failed."""
    assert ModelFailure("failed").cause is None

    failure = ModelFailure("failed", cause="rate-limited")
    assert failure.cause == "rate-limited"
    assert str(failure) == "failed"


def test_turn_end_serializes_a_finish_only_when_it_is_set() -> None:
    """ADR 0026 D4: additive; an ordinary turn end is unchanged."""
    plain = TurnEnd(stop_reason="end-turn", usage=TokenUsage())
    assert set(plain.model_dump()) == {"stop_reason", "usage"}

    cut = TurnEnd(stop_reason="length", usage=TokenUsage(), finish="output-limit")
    assert cut.model_dump()["finish"] == "output-limit"
    assert TurnEnd.model_validate(cut.model_dump()) == cut


def test_complete_tool_call_serializes_without_the_incomplete_flag() -> None:
    call = ToolCallRequest(call_id="c1", tool_name="echo", input={})
    assert call.model_dump() == {"call_id": "c1", "tool_name": "echo", "input": {}}

    cut = ToolCallRequest(
        call_id="c1", tool_name="echo", input={}, input_incomplete=True
    )
    assert cut.model_dump()["input_incomplete"] is True
    assert ToolCallRequest.model_validate(cut.model_dump()) == cut
