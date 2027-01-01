"""A child run that fails for a programming mistake leaves a trace in the host's log.

The model and the events keep the fixed sentence; the log names the class of the
exception and the place in the code, never its message.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.context import RunContext
from loopplane.gateway.spi import ErrorOutput
from loopplane.tools.background import make_background_supervisor
from loopplane.tools.messaging import make_swarm_supervisor
from loopplane.tools.scheduling import make_schedule_supervisor
from loopplane.tools.subagent import SpawnSubagentAdapter

pytestmark = pytest.mark.anyio

_SECRET = "do-not-log at private/path"


async def _subagent(build: Any) -> str:
    adapter = SpawnSubagentAdapter(build_child_host=build, max_subagent_depth=1)
    context = RunContext(session_id="s", working_scope=Path("."))
    (output,) = [
        output
        async for output in adapter.invoke("spawn_subagent", {"task": "x"}, context)
    ]
    assert isinstance(output, ErrorOutput)
    return output.message


async def _background(build: Any) -> str | None:
    async with anyio.create_task_group() as group:
        tasks = make_background_supervisor(group, build_child_host=build, max_tasks=1)
        tasks.create("x", allowed_tools=None, child_depth=1, working_scope=Path("."))
    return tasks.list_tasks()[0].result


class _NoWait:
    async def sleep(self, seconds: float) -> None:
        await anyio.lowlevel.checkpoint()


async def _schedule(build: Any) -> str | None:
    async with anyio.create_task_group() as group:
        schedules = make_schedule_supervisor(
            group, build_child_host=build, max_schedules=1, sleeper=_NoWait()
        )
        schedules.create(
            "x",
            delay_seconds=1,
            interval_seconds=None,
            allowed_tools=None,
            child_depth=1,
            working_scope=Path("."),
        )
    return schedules.list_schedules()[0].last_result


async def _swarm(build: Any) -> str | None:
    async with anyio.create_task_group() as group:
        swarm = make_swarm_supervisor(
            group,
            build_member_host=lambda _supervisor, _member, *rest: build(*rest),
            max_members=1,
            max_messages=1,
        )
        swarm.dispatch("x", allowed_tools=None, child_depth=1, working_scope=Path("."))
    return swarm.list_members()[0].reply


@pytest.mark.parametrize(
    ("start", "answer", "kind"),
    [
        (_subagent, "subagent run failed", "subagent"),
        (_background, "background task failed", "background task"),
        (_schedule, "scheduled task failed", "scheduled task"),
        (_swarm, "swarm member failed", "swarm member"),
    ],
)
async def test_the_log_says_why_a_child_could_not_run(
    start: Callable[[Any], Awaitable[str | None]],
    answer: str,
    kind: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    def without_the_budget(depth: int, tools: Any, scope: Path, fanout: Any) -> Any:
        raise AssertionError("not called")

    def broken(*_arguments: Any) -> Any:
        raise ExceptionGroup("outer", [ValueError(_SECRET)])

    assert await start(without_the_budget) == answer
    assert await start(broken) == answer

    mistake, group = [r for r in caplog.records if r.name.startswith("loopplane")]
    assert mistake.levelno == group.levelno == logging.WARNING
    assert mistake.getMessage().startswith(f"a {kind} failed (TypeError at ")
    # A group says nothing by itself, so its first cause is named.
    assert group.getMessage().startswith(f"a {kind} failed (ValueError")
    assert _SECRET not in caplog.text
    assert "private/path" not in caplog.text


async def test_the_log_names_the_place_of_the_mistake(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(*_arguments: Any) -> Any:
        return {}["x"]

    await _subagent(broken)

    line = broken.__code__.co_firstlineno + 1
    assert caplog.messages == [f"a subagent failed (KeyError at {__name__}:{line})"]
