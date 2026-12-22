"""ADR 0026 D1, D4, D5: the loop says why a run ended and the host returns it.

The event's own contract is in ``tests/contract/test_runtime_events.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from loopplane.controller.controller import RuntimeController
from loopplane.gateway import ToolGateway
from loopplane.hooks import HookRegistry
from loopplane.hooks.decisions import PromptBlock
from loopplane.hooks.points import LifecyclePoint
from loopplane.host import LoopPlaneHost, RuntimeConfig
from loopplane.model import (
    ModelFailure,
    ModelIncrement,
    ModelRequest,
    ScriptedFailure,
    ScriptedModel,
    ScriptedOverflow,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    TurnEnd,
)
from tests.hooks_helpers import Recorder, build_with_hooks, text_script
from tests.integration.conftest import ECHO_TOOL, EventCollector

pytestmark = pytest.mark.anyio


def _ending(events: Sequence[Any]) -> dict[str, Any]:
    assert events[-1].type == "run-terminated"
    return dict(events[-1].payload.model_dump())


class _FinishingModel:
    """Plays turns of (increments, finish); ``finish`` as an adapter would set it."""

    def __init__(self, *turns: tuple[list[ModelIncrement], str | None]) -> None:
        self._turns = list(turns)

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        increments, finish = self._turns.pop(0)
        for increment in increments:
            yield increment
        yield TurnEnd.model_validate(
            {"stop_reason": "x", "usage": TokenUsage(), "finish": finish}
        )


_ECHO_CALL = ToolCallRequest(call_id="c1", tool_name="echo", input={"text": "a"})


async def test_the_last_turn_sets_the_cause() -> None:
    model = _FinishingModel(([TextIncrement(text="half a")], "output-limit"))
    collector = EventCollector()

    outcome = await LoopPlaneHost(RuntimeConfig(model=model)).run("hi", collector)

    assert _ending(collector.events).get("cause") == "output-limit"
    assert outcome.termination_reason == "natural-completion"
    assert getattr(outcome, "cause", "missing") == "output-limit"


async def test_a_cut_turn_whose_tools_ran_sets_no_cause() -> None:
    model = _FinishingModel(
        ([_ECHO_CALL], "output-limit"),
        ([TextIncrement(text="done")], None),
    )
    collector = EventCollector()
    host = LoopPlaneHost(RuntimeConfig(model=model, tools=(ECHO_TOOL,)))

    outcome = await host.run("hi", collector)

    assert "tool-call-completed" in collector.types
    assert _ending(collector.events).get("cause") is None
    assert getattr(outcome, "cause", "missing") is None


async def test_overflow_without_compaction_is_context_too_long() -> None:
    model = ScriptedModel(script=[ScriptedOverflow()], context_capacity=100_000)
    collector = EventCollector()

    await LoopPlaneHost(RuntimeConfig(model=model)).run("hi", collector)

    ending = _ending(collector.events)
    assert ending["reason"] == "unrecoverable-error"
    assert ending.get("cause") == "context-too-long"


async def test_overflow_after_compaction_is_context_too_long(tmp_path: Path) -> None:
    turns = [ScriptedTurn(increments=[TextIncrement(text="ok")]) for _ in range(8)]
    overflows = [ScriptedOverflow(), ScriptedOverflow()]
    model = ScriptedModel(script=[*turns, *overflows], context_capacity=100_000)
    sink = Recorder()
    # The assembler is what compacts and retries.
    controller = RuntimeController(
        model=model, gateway=ToolGateway(), event_sink=sink, enable_assembly=True
    )
    session_id = controller.create_session(working_scope=tmp_path)

    for number in range(9):
        await controller.drive(session_id, [TextBlock(text=f"message {number}")])

    # Both overflows were consumed: the loop compacted and retried once.
    assert model._cursor == 10
    assert _ending(sink.events).get("cause") == "context-too-long"


async def test_a_hook_blocked_prompt_says_so(tmp_path: Path) -> None:
    registry = HookRegistry()
    registry.register(
        LifecyclePoint.user_prompt_submit, lambda _p: PromptBlock(reason="moderated")
    )
    sink = Recorder()
    controller, session_id, _ = build_with_hooks(
        text_script(), sink, registry, working_scope=tmp_path
    )

    await controller.drive(session_id, [TextBlock(text="hi")])

    ending = _ending(sink.events)
    assert ending["reason"] == "cancelled"
    assert ending.get("cause") == "prompt-blocked"


async def test_a_foreign_exception_has_no_cause() -> None:
    error = RuntimeError("rate_limit_error 429")
    model = ScriptedModel(
        script=[ScriptedFailure(error=error)], context_capacity=100_000
    )
    collector = EventCollector()

    outcome = await LoopPlaneHost(RuntimeConfig(model=model)).run("hi", collector)

    ending = _ending(collector.events)
    assert ending["reason"] == "unrecoverable-error"
    assert "cause" in ending
    assert ending["cause"] is None
    assert getattr(outcome, "cause", "missing") is None


async def test_a_hosts_own_model_can_name_a_cause() -> None:
    model = ScriptedModel(
        script=[ScriptedFailure(error=ModelFailure("busy", cause="rate-limited"))],
        context_capacity=100_000,
    )
    collector = EventCollector()

    await LoopPlaneHost(RuntimeConfig(model=model)).run("hi", collector)

    assert _ending(collector.events)["cause"] == "rate-limited"


@pytest.mark.parametrize(
    "cause", ["output-limit", "context-too-long", "prompt-blocked", "nonsense"]
)
async def test_a_failure_names_only_a_failure_cause(cause: str) -> None:
    model = ScriptedModel(
        script=[ScriptedFailure(error=ModelFailure("no", cause=cause))],  # type: ignore[arg-type]
        context_capacity=100_000,
    )
    collector = EventCollector()

    await LoopPlaneHost(RuntimeConfig(model=model)).run("hi", collector)

    ending = _ending(collector.events)
    assert ending["reason"] == "unrecoverable-error"
    assert ending["cause"] is None
