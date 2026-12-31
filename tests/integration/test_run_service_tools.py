"""Tools that need a run service are offered only to a run that has it.

``host.run`` owns background tasks, schedules, swarm members and worktrees; a
conversation has nothing that could own them, and every call to such a tool failed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.context import RunContext, RunService
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.model import (
    ModelRequest,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    TurnEnd,
)

pytestmark = pytest.mark.anyio

_FAMILIES = {
    "max_background_tasks": {
        "task_create",
        "task_get",
        "task_list",
        "task_stop",
        "task_output",
    },
    "max_schedules": {
        "schedule_create",
        "schedule_get",
        "schedule_list",
        "schedule_cancel",
    },
    "max_swarm_members": {
        "swarm_dispatch",
        "swarm_get",
        "swarm_list",
        "message_send",
        "message_inbox",
    },
    "max_worktrees": {
        "worktree_create",
        "worktree_list",
        "worktree_remove",
    },
}
_NEEDS_A_SERVICE = set().union(*_FAMILIES.values())


class _Model:
    """Records the tools of every request; can make one tool call first, and then
    waits until ``requests`` requests have come."""

    def __init__(
        self, call: ToolCallRequest | None = None, *, requests: int = 0
    ) -> None:
        self.offered: list[set[str]] = []
        self._requests = requests
        self._enough = anyio.Event()
        self._call = call

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[Any]:
        self.offered.append({tool.name for tool in request.tools})
        if len(self.offered) >= self._requests:
            self._enough.set()
        call, self._call = self._call, None
        if call is not None:
            yield call
        else:
            with anyio.fail_after(10):
                await self._enough.wait()
            yield TextIncrement(text="done")
        yield TurnEnd(
            stop_reason="end-turn" if call is None else "tool-use", usage=TokenUsage()
        )


def _host(
    tmp_path: Path, model: _Model, caps: Iterable[str] = _FAMILIES
) -> LoopPlaneHost:
    config = RuntimeConfig(
        model=model,
        storage=StorageConfig(root=tmp_path / "data"),
        max_subagent_depth=1,
        max_swarm_messages=1,
        **dict.fromkeys(caps, 1),
    )
    return LoopPlaneHost(config, working_scope=tmp_path)


async def _ignore(_event: Any) -> None:
    return None


async def test_a_one_shot_run_is_offered_every_tool(tmp_path: Path) -> None:
    model = _Model()
    await _host(tmp_path, model).run("go", _ignore)
    assert model.offered == [_NEEDS_A_SERVICE | {"spawn_subagent"}]


@pytest.mark.parametrize("cap", _FAMILIES)
async def test_each_cap_alone_brings_its_own_tools(tmp_path: Path, cap: str) -> None:
    model = _Model()
    await _host(tmp_path, model, [cap]).run("go", _ignore)
    assert model.offered == [_FAMILIES[cap] | {"spawn_subagent"}]


async def test_a_conversation_is_offered_only_the_tools_that_work(
    tmp_path: Path,
) -> None:
    model = _Model()
    host = _host(tmp_path, model)
    async with host.session(_ignore) as session:
        await session.submit("go")
    async with host.resume_session(session.session_id, _ignore) as session:
        await session.submit("go on")
    assert model.offered == [{"spawn_subagent"}] * 2


async def test_a_swarm_member_keeps_the_message_tools(tmp_path: Path) -> None:
    model = _Model(
        ToolCallRequest(
            call_id="c", tool_name="swarm_dispatch", input={"instruction": "part"}
        ),
        requests=3,
    )
    await _host(tmp_path, model).run("go", _ignore)
    # The member runs beside its parent; every request sees all the tools.
    assert len(model.offered) == 3
    assert all(names >= _NEEDS_A_SERVICE for names in model.offered)


async def test_a_call_to_a_tool_that_was_not_offered_is_still_refused(
    tmp_path: Path,
) -> None:
    call = ToolCallRequest(call_id="c", tool_name="task_list", input={})
    host = _host(tmp_path, _Model(call))
    seen: list[Any] = []

    async def on_event(event: Any) -> None:
        seen.append(event)

    async with host.session(on_event) as session:
        await session.submit("go")

    [ended] = [e.payload for e in seen if e.type == "tool-call-completed"]
    assert ended.outcome == "failure"


@pytest.mark.parametrize(
    "service", ["background_tasks", "schedules", "swarm", "worktrees"]
)
def test_the_context_names_the_services_it_does_not_have(
    tmp_path: Path, service: RunService
) -> None:
    context = RunContext(session_id="s", working_scope=tmp_path)
    assert service in context.missing_services
    setattr(context, service, object())
    assert service not in context.missing_services
    assert len(context.missing_services) == 3
