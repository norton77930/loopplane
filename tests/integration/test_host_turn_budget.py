"""Issue #66: ``turn_budget`` limits the model turns of each message on ``run``,
``session`` and ``resume_session``. It is never stored.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextIncrement,
    ToolCallRequest,
)
from tests.cli_helpers import build_looping_model

from .conftest import EventCollector

pytestmark = pytest.mark.anyio


def _tool_turn(call_id: str) -> ScriptedTurn:
    return ScriptedTurn(
        increments=[ToolCallRequest(call_id=call_id, tool_name="absent", input={})],
        stop_reason="tool-use",
    )


def _three_turns(prefix: str) -> list[ScriptedTurn]:
    return [
        _tool_turn(f"{prefix}1"),
        _tool_turn(f"{prefix}2"),
        ScriptedTurn(increments=[TextIncrement(text="done")]),
    ]


def _host(tmp_path: Path, model: object) -> LoopPlaneHost:
    return LoopPlaneHost(
        RuntimeConfig(
            model=model,  # type: ignore[arg-type]
            storage=StorageConfig(root=tmp_path / "store"),
        ),
        working_scope=tmp_path,
    )


async def test_run_stops_at_the_turn_budget_and_has_none_by_default(
    tmp_path: Path,
) -> None:
    host = _host(
        tmp_path,
        ScriptedModel(
            script=[_tool_turn("a"), *_three_turns("b")], context_capacity=100_000
        ),
    )

    limited = await host.run("go", EventCollector(), turn_budget=1)
    free = await host.run("go", EventCollector())

    assert (limited.termination_reason, limited.turns_taken) == (
        "turn-budget-exhausted",
        1,
    )
    assert (free.termination_reason, free.turns_taken) == ("natural-completion", 3)


async def test_session_limits_each_message(tmp_path: Path) -> None:
    host = _host(tmp_path, build_looping_model())

    async with host.session(EventCollector(), turn_budget=2) as session:
        first = await session.submit("one")
        second = await session.submit("two")

    assert [first.turns_taken, second.turns_taken] == [2, 2]
    assert second.termination_reason == "turn-budget-exhausted"


async def test_a_reopened_conversation_has_only_the_budget_it_is_given(
    tmp_path: Path,
) -> None:
    """Not stored: not on resume, not on a follow-up (``continues``), not on a
    fork."""
    model = ScriptedModel(
        script=[
            _tool_turn("a"),
            *_three_turns("b"),
            _tool_turn("c"),
            _tool_turn("d"),
        ],
        context_capacity=100_000,
    )
    host = _host(tmp_path, model)
    async with host.session(EventCollector(), turn_budget=1) as session:
        await session.submit("one")
        session_id = session.session_id

    async with host.resume_session(session_id, EventCollector()) as resumed:
        free = await resumed.submit("two")
        async with host.resume_session(
            session_id, EventCollector(), continues=resumed, turn_budget=1
        ) as follow_up:
            limited = await follow_up.submit("three")
    fork_id = await host.fork_session(session_id, principal_id=None, source_sequence=0)
    async with host.resume_session(fork_id, EventCollector(), turn_budget=1) as fork:
        forked = await fork.submit("four")

    assert (free.termination_reason, free.turns_taken) == ("natural-completion", 3)
    assert (limited.termination_reason, limited.turns_taken) == (
        "turn-budget-exhausted",
        1,
    )
    assert (forked.termination_reason, forked.turns_taken) == (
        "turn-budget-exhausted",
        1,
    )


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "2"])
async def test_a_budget_that_is_not_a_count_is_refused_before_anything_exists(
    tmp_path: Path, value: object
) -> None:
    events = EventCollector()
    host = _host(tmp_path, build_looping_model())

    with pytest.raises(ValueError, match="turn_budget"):
        await host.run("go", events, turn_budget=value)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="turn_budget"):
        async with host.session(events, turn_budget=value):  # type: ignore[arg-type]
            pass
    assert events.events == []
    assert host.list_sessions() == []

    async with host.session(events, turn_budget=1) as session:
        await session.submit("go")
        # Refused before the open session is closed for its follow-up.
        with pytest.raises(ValueError, match="turn_budget"):
            async with host.resume_session(
                session.session_id,
                events,
                continues=session,
                turn_budget=value,  # type: ignore[arg-type]
            ):
                pass
        again = await session.submit("still open")

    assert again.termination_reason == "turn-budget-exhausted"


async def test_the_budget_of_the_source_is_not_taken_over(tmp_path: Path) -> None:
    model = ScriptedModel(
        script=[_tool_turn("a"), *_three_turns("b"), *_three_turns("c")],
        context_capacity=100_000,
    )
    host = _host(tmp_path, model)
    async with host.session(EventCollector(), turn_budget=1) as session:
        await session.submit("one")
        session_id = session.session_id
        # Forked while the source still has its budget.
        fork_id = await host.fork_session(
            session_id, principal_id=None, source_sequence=0
        )
        async with host.resume_session(
            session_id, EventCollector(), continues=session
        ) as follow_up:
            continued = await follow_up.submit("two")
    async with host.resume_session(fork_id, EventCollector()) as fork:
        forked = await fork.submit("three")

    assert (continued.termination_reason, continued.turns_taken) == (
        "natural-completion",
        3,
    )
    assert (forked.termination_reason, forked.turns_taken) == (
        "natural-completion",
        3,
    )
