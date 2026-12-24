"""The event numbers of a resumed conversation go on rising, and what the model gets
stays a valid history (ADR 0029 D5 and D9), through the public host."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

import pytest

from loopplane.checkpoint import (
    AssistantMessageRecord,
    CheckpointRecord,
    FileCheckpointStore,
)
from loopplane.checkpoint.base import CheckpointStore
from loopplane.checkpoint.sqlite import SqliteCheckpointStore
from loopplane.controller.controller import RuntimeController
from loopplane.events import RunTerminatedEvent
from loopplane.gateway import ToolGateway
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig
from loopplane.model import (
    Message,
    ModelBoundary,
    ModelIncrement,
    ModelRequest,
    TextIncrement,
    TokenUsage,
    ToolCallBlock,
    ToolResultBlock,
    TurnEnd,
)

from .conftest import ECHO_TOOL, EventCollector, tool_then_text_model

pytestmark = pytest.mark.anyio

Backend = Literal["file", "sqlite"]
_backends = pytest.mark.parametrize("backend", ["file", "sqlite"])


class _RecordingModel:
    """Answers every request and keeps what it was sent."""

    def __init__(self) -> None:
        self.requests: list[tuple[Message, ...]] = []

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.requests.append(tuple(request.context))
        yield TextIncrement(text="ok")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


def _host(root: Path, backend: Backend, model: ModelBoundary) -> LoopPlaneHost:
    return LoopPlaneHost(
        RuntimeConfig(
            model=model,
            tools=(ECHO_TOOL,),
            storage=StorageConfig(root=root, checkpoint_backend=backend),
        ),
        working_scope=root,
    )


def _store(root: Path, backend: Backend) -> CheckpointStore:
    """The checkpoint store that ``_host`` uses under ``root``."""
    if backend == "sqlite":
        return SqliteCheckpointStore(root / "checkpoints.sqlite3")
    return FileCheckpointStore(root)


def _numbers_of_an_answered_run(sink: EventCollector) -> list[int]:
    end = sink.events[-1]
    assert isinstance(end, RunTerminatedEvent)
    assert end.payload.reason == "natural-completion"
    return [event.sequence for event in sink.events]


async def _start(host: LoopPlaneHost) -> tuple[str, list[int]]:
    """Open a conversation, send one message and close it: its id and event numbers."""
    sink = EventCollector()
    async with host.session(sink) as session:
        await session.submit("hello")
    return session.session_id, _numbers_of_an_answered_run(sink)


async def _go_on(host: LoopPlaneHost, session_id: str, scope: Path) -> list[int]:
    """The same for one more opening of an old conversation."""
    sink = EventCollector()
    async with host.resume_session(session_id, sink, working_scope=scope) as session:
        await session.submit("again")
    return _numbers_of_an_answered_run(sink)


async def _killed_in_a_call(tmp_path: Path, backend: Backend) -> tuple[Path, str]:
    """A store as a crash inside a tool call leaves it: the records of a real run, cut
    after the assistant message that holds the call."""
    whole, cut = tmp_path / "whole", tmp_path / "cut"
    session_id, _ = await _start(_host(whole, backend, tool_then_text_model()))
    records, _ = _store(whole, backend).load(session_id)
    kept: list[CheckpointRecord] = []
    for record in records:
        kept.append(record)
        if isinstance(record, AssistantMessageRecord):
            break
    assert len(kept) < len(records)
    store = _store(cut, backend)
    for record in kept:
        await store.append(record)
    return cut, session_id


def _assert_every_call_is_answered_next(messages: tuple[Message, ...]) -> None:
    calls = 0
    for index, message in enumerate(messages):
        called = [b.call_id for b in message.blocks if isinstance(b, ToolCallBlock)]
        if called:
            calls += 1
            following = messages[index + 1].blocks
            assert [getattr(b, "call_id", None) for b in following] == called
    results = [m for m in messages if isinstance(m.blocks[0], ToolResultBlock)]
    assert len(results) == calls == 1


@_backends
@pytest.mark.parametrize("restarted", [False, True], ids=["same-host", "new-host"])
async def test_numbers_rise_over_every_opening(
    tmp_path: Path, backend: Backend, restarted: bool
) -> None:
    host = _host(tmp_path, backend, _RecordingModel())
    session_id, numbers = await _start(host)
    openings = [numbers]
    for _ in range(3):
        if restarted:
            host = _host(tmp_path, backend, _RecordingModel())
        openings.append(await _go_on(host, session_id, tmp_path))

    assert openings[0][0] == 1
    for numbers in openings:
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))
    for earlier, later in zip(openings, openings[1:], strict=False):
        assert later[0] > earlier[-1]


@_backends
async def test_the_model_gets_a_killed_call_with_its_result_every_time(
    tmp_path: Path, backend: Backend
) -> None:
    root, session_id = await _killed_in_a_call(tmp_path, backend)

    for _ in range(3):
        model = _RecordingModel()
        await _go_on(_host(root, backend, model), session_id, root)
        (messages,) = model.requests
        _assert_every_call_is_answered_next(messages)


@_backends
async def test_resume_diagnostics_are_numbered_in_the_new_range(
    tmp_path: Path, backend: Backend
) -> None:
    """Through the controller: they are sent before ``resume_session`` binds its
    consumer. An opening that stores no record repeats them unchanged."""
    root, session_id = await _killed_in_a_call(tmp_path, backend)
    records, _ = _store(root, backend).load(session_id)

    for _ in range(2):
        sink = EventCollector()
        controller = RuntimeController(
            model=_RecordingModel(),
            gateway=ToolGateway(),
            event_sink=sink,
            checkpoint_store=_store(root, backend),
        )
        await controller.resume(session_id, working_scope=root)
        (repair,) = sink.events
        assert repair.type == "diagnostic"
        assert repair.sequence == (records[-1].sequence + 1) * 1_000_000
