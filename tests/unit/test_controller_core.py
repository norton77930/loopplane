"""Direct unit tests for the controller package's harness-free public surface
(contracts/run-lifecycle.md): session-state wire values and the frozen
consumer-request models.

Dispatcher and BatchingSink behavior is covered by
tests/contract/test_run_lifecycle.py; this file only pins the contract shapes
that need no runtime harness.
"""

from __future__ import annotations

import typing
from collections.abc import AsyncIterator
from pathlib import Path

import anyio
import pytest
from pydantic import ValidationError

import loopplane.controller as controller
from loopplane.checkpoint import (
    AssistantMessageRecord,
    FileCheckpointStore,
    SessionMetaRecord,
    TerminationRecord,
    UserInputRecord,
)
from loopplane.controller import (
    ApprovalDecision,
    Cancel,
    QuestionAnswer,
    SessionState,
    SubmitInput,
)
from loopplane.controller.controller import RuntimeController
from loopplane.events import RunTerminatedEvent, RuntimeEvent
from loopplane.gateway import ToolGateway
from loopplane.hooks import HookDispatcher, HookRegistry, LifecyclePoint
from loopplane.model import ModelIncrement, ModelRequest, TextBlock, TextIncrement


def test_session_state_wire_values_are_stable() -> None:
    assert set(typing.get_args(SessionState)) == {
        "created",
        "active",
        "suspended",
        "terminated",
    }


def test_public_surface_exports_resolve() -> None:
    for name in controller.__all__:
        assert getattr(controller, name) is not None


def test_submit_input_is_frozen() -> None:
    request = SubmitInput(blocks=(TextBlock(text="hi"),))
    with pytest.raises(ValidationError):
        request.blocks = ()  # type: ignore[misc]


def test_approval_decision_validates_decision_and_scope() -> None:
    decision = ApprovalDecision(request_id="r1", decision="allow")
    assert decision.scope == "once"
    assert decision.reason is None
    with pytest.raises(ValidationError):
        ApprovalDecision(request_id="r1", decision="maybe")
    with pytest.raises(ValidationError):
        ApprovalDecision(request_id="r1", decision="deny", scope="forever")


def test_question_answer_requires_answers() -> None:
    answer = QuestionAnswer(request_id="q1", answers=("yes",))
    assert answer.answers == ("yes",)
    with pytest.raises(ValidationError):
        QuestionAnswer(request_id="q1")  # type: ignore[call-arg]


def test_cancel_is_a_frozen_marker() -> None:
    assert Cancel() == Cancel()


def _checkpoint_store(base_dir: Path) -> FileCheckpointStore:
    return FileCheckpointStore(base_dir / "sessions")


class _SingleTextModel:
    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(
        self, _request: ModelRequest
    ) -> AsyncIterator[ModelIncrement]:
        yield TextIncrement(text="complete")


@pytest.mark.anyio
async def test_terminal_record_is_persisted_in_append_order_before_forwarding(
    tmp_path: Path,
) -> None:
    store = _checkpoint_store(tmp_path)
    forwarded_terminal_records: list[TerminationRecord] = []

    async def sink(event: RuntimeEvent) -> None:
        if isinstance(event, RunTerminatedEvent):
            records, problems = store.load(event.session_id)
            assert problems == []
            assert isinstance(records[-1], TerminationRecord)
            forwarded_terminal_records.append(records[-1])

    runtime = RuntimeController(
        model=_SingleTextModel(),
        gateway=ToolGateway(),
        event_sink=sink,
        checkpoint_store=store,
    )
    session_id = runtime.create_session(working_scope=tmp_path)

    await runtime.drive(session_id, [TextBlock(text="hello")])

    records, problems = store.load(session_id)
    assert problems == []
    assert [type(record) for record in records] == [
        SessionMetaRecord,
        UserInputRecord,
        AssistantMessageRecord,
        TerminationRecord,
    ]
    assert [record.sequence for record in records] == [1, 2, 3, 4]
    assert forwarded_terminal_records == [records[-1]]


class _FirstTurnWaits:
    def __init__(self) -> None:
        self.started = anyio.Event()
        self.release = anyio.Event()
        self._turns = 0

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(
        self, _request: ModelRequest
    ) -> AsyncIterator[ModelIncrement]:
        self._turns += 1
        if self._turns == 1:
            self.started.set()
            await self.release.wait()
        yield TextIncrement(text="complete")


async def _ignore(_event: RuntimeEvent) -> None:
    return None


@pytest.mark.anyio
async def test_a_session_is_running_until_the_last_of_its_runs_ends(
    tmp_path: Path,
) -> None:
    model = _FirstTurnWaits()
    runtime = RuntimeController(
        model=model,
        gateway=ToolGateway(),
        event_sink=_ignore,
        checkpoint_store=_checkpoint_store(tmp_path),
    )
    session_id = runtime.create_session(working_scope=tmp_path)

    async with anyio.create_task_group() as runs:
        runs.start_soon(runtime.drive, session_id, [TextBlock(text="old")])
        await model.started.wait()
        await runtime.resume(session_id, working_scope=tmp_path)
        await runtime.drive(session_id, [TextBlock(text="new")])

        assert runtime.is_running(session_id)
        model.release.set()

    assert not runtime.is_running(session_id)


@pytest.mark.anyio
@pytest.mark.parametrize("waiting_in", ["model", "hook"])
async def test_a_cancelled_run_is_no_longer_running(
    tmp_path: Path, waiting_in: str
) -> None:
    model = _FirstTurnWaits()

    async def wait_in_hook(_payload: object) -> None:
        model.started.set()
        await model.release.wait()

    registry = HookRegistry()
    if waiting_in == "hook":
        registry.register(LifecyclePoint.session_start, wait_in_hook)
    runtime = RuntimeController(
        model=model,
        gateway=ToolGateway(),
        event_sink=_ignore,
        hooks=HookDispatcher(registry),
    )
    session_id = runtime.create_session(working_scope=tmp_path)

    async with anyio.create_task_group() as runs:
        runs.start_soon(runtime.drive, session_id, [TextBlock(text="hi")])
        await model.started.wait()
        assert runtime.is_running(session_id)
        runs.cancel_scope.cancel()

    assert not runtime.is_running(session_id)
