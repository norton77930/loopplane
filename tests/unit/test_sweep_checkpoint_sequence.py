"""Metadata writes on a loaded session share its recorder's sequence allocator,
so a rename/star between turns never collides with the next turn's records."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path

import anyio
import pytest

from loopplane.checkpoint import FileCheckpointStore, SessionMetaRecord
from loopplane.checkpoint.base import CheckpointStore
from loopplane.checkpoint.records import CheckpointRecord
from loopplane.checkpoint.sqlite import SqliteCheckpointStore
from loopplane.controller.controller import RuntimeController
from loopplane.events import RuntimeEvent
from loopplane.gateway import ToolGateway
from loopplane.model import ModelIncrement, ModelRequest, TextBlock, TextIncrement

pytestmark = pytest.mark.anyio

_STORES: list[Callable[[Path], CheckpointStore]] = [
    lambda root: FileCheckpointStore(root / "file"),
    lambda root: SqliteCheckpointStore(root / "sqlite" / "checkpoint.db"),
]


async def _discard(_event: RuntimeEvent) -> None:
    return None


class _TextModel:
    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        yield TextIncrement(text="ok")


def _controller(store: CheckpointStore) -> RuntimeController:
    return RuntimeController(
        model=_TextModel(),
        gateway=ToolGateway(),
        event_sink=_discard,
        checkpoint_store=store,
    )


def _assert_sequences_strictly_increasing(store: CheckpointStore, sid: str) -> None:
    records, problems = store.load(sid)
    assert problems == []
    sequences = [record.sequence for record in records]
    assert len(sequences) == len(set(sequences)), sequences
    assert sequences == sorted(sequences), sequences


@pytest.mark.parametrize("factory", _STORES, ids=["file", "sqlite"])
async def test_metadata_between_turns_does_not_collide(
    tmp_path: Path, factory: Callable[[Path], CheckpointStore]
) -> None:
    store = factory(tmp_path)
    controller = _controller(store)
    sid = controller.create_session(working_scope=tmp_path, principal_id="owner")

    await controller.drive(sid, [TextBlock(text="one")])
    await controller.set_session_title(sid, "Renamed")
    await controller.set_session_starred(sid, True)
    await controller.drive(sid, [TextBlock(text="two")])

    _assert_sequences_strictly_increasing(store, sid)
    [summary] = store.list_sessions()
    assert summary.label == "Renamed"
    assert summary.starred is True


@pytest.mark.parametrize("factory", _STORES, ids=["file", "sqlite"])
async def test_metadata_before_first_turn_does_not_collide(
    tmp_path: Path, factory: Callable[[Path], CheckpointStore]
) -> None:
    store = factory(tmp_path)
    controller = _controller(store)
    sid = controller.create_session(working_scope=tmp_path, principal_id="owner")

    await controller.set_session_title(sid, "Early")
    await controller.set_session_context(
        sid,
        principal_id="owner",
        context_id="docs",
        context_name="Docs",
        context_workspace_label=None,
        context_status="ready",
    )
    await controller.drive(sid, [TextBlock(text="one")])
    await controller.set_session_starred(sid, True)
    await controller.drive(sid, [TextBlock(text="two")])

    _assert_sequences_strictly_increasing(store, sid)
    records, _ = store.load(sid)
    assert isinstance(records[0], SessionMetaRecord)
    [summary] = store.list_sessions()
    assert summary.label == "Early"
    assert summary.starred is True
    assert summary.context_id == "docs"


def _gate_first_append(store: CheckpointStore, gate: anyio.Event) -> None:
    real = store.append
    pending = [True]

    async def gated(record: CheckpointRecord) -> None:
        if pending:
            pending.clear()
            await gate.wait()
        await real(record)

    store.append = gated  # type: ignore[method-assign]


@pytest.mark.parametrize("factory", _STORES, ids=["file", "sqlite"])
async def test_rename_while_initial_meta_is_in_flight_is_kept(
    tmp_path: Path, factory: Callable[[Path], CheckpointStore]
) -> None:
    store = factory(tmp_path)
    controller = _controller(store)
    sid = controller.create_session(working_scope=tmp_path, principal_id="owner")
    gate = anyio.Event()
    _gate_first_append(store, gate)

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(controller.drive, sid, [TextBlock(text="one")])
        for _ in range(5):
            await anyio.sleep(0)
        task_group.start_soon(controller.set_session_title, sid, "Renamed")
        for _ in range(5):
            await anyio.sleep(0)
        gate.set()

    _assert_sequences_strictly_increasing(store, sid)
    [summary] = store.list_sessions()
    assert summary.label == "Renamed"


@pytest.mark.parametrize("factory", _STORES, ids=["file", "sqlite"])
async def test_concurrent_metadata_writes_both_survive(
    tmp_path: Path, factory: Callable[[Path], CheckpointStore]
) -> None:
    store = factory(tmp_path)
    controller = _controller(store)
    sid = controller.create_session(working_scope=tmp_path, principal_id="owner")
    await controller.drive(sid, [TextBlock(text="one")])
    gate = anyio.Event()
    _gate_first_append(store, gate)

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(controller.set_session_title, sid, "Renamed")
        for _ in range(5):
            await anyio.sleep(0)
        task_group.start_soon(controller.set_session_starred, sid, True)
        for _ in range(5):
            await anyio.sleep(0)
        gate.set()

    _assert_sequences_strictly_increasing(store, sid)
    [summary] = store.list_sessions()
    assert summary.label == "Renamed"
    assert summary.starred is True
