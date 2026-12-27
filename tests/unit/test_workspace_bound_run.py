"""095 FR-002/FR-005: a run is offered workspace-bound tools only when the host
caller opened or resumed its session with ``workspace_bound=True`` and an
explicit working scope.

The boolean is per run and not checkpointed: a resume without the keyword is
unbound again, and so are forks and one-shot runs. A marked tool call that
reaches an unbound run anyway is denied by the gateway and nothing executes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from loopplane.checkpoint import FileCheckpointStore
from loopplane.context import RunContext
from loopplane.controller.controller import RuntimeController
from loopplane.errors import ErrorCategory
from loopplane.events import RuntimeEvent
from loopplane.gateway import WORKSPACE_NOT_BOUND_REASON, ToolGateway
from loopplane.gateway.spi import AdapterOutput
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig, ToolSpec
from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    OutputBlock,
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    ToolCallRequest,
    ToolDescriptor,
)

pytestmark = pytest.mark.anyio

BOUND_TOOL = "bound_write"


class _RecordingModel(ScriptedModel):
    def __init__(
        self, script: list[ScriptedTurn], context_capacity: int = 100_000
    ) -> None:
        super().__init__(script=script, context_capacity=context_capacity)
        self.requests: list[ModelRequest] = []

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.requests.append(request)
        async for increment in super().stream_turn(request):
            yield increment


class _MarkedAdapter:
    """A one-tool adapter registered as workspace-bound-only."""

    def __init__(self) -> None:
        self.invocations: list[dict[str, object]] = []

    def describe(self) -> list[ToolDescriptor]:
        return [
            ToolDescriptor(
                name=BOUND_TOOL,
                description="writes inside the bound folder",
                input_schema={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "additionalProperties": False,
                },
            )
        ]

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        self.invocations.append(call_input)
        yield TextBlock(text="written")

    async def shutdown(self) -> None:
        return None


async def _echo(
    call_input: dict[str, object], context: RunContext
) -> list[OutputBlock]:
    return [TextBlock(text="echo")]


ECHO = ToolSpec(
    descriptor=ToolDescriptor(
        name="echo",
        description="echo",
        input_schema={"type": "object", "properties": {}},
    ),
    handler=_echo,
)


async def _discard(_event: RuntimeEvent) -> None:
    return None


class _Events:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)

    def first(self, kind: str) -> RuntimeEvent:
        return next(e for e in self.events if e.type == kind)


def _text_turns(count: int) -> list[ScriptedTurn]:
    return [ScriptedTurn(increments=[TextIncrement(text="ok")]) for _ in range(count)]


def _bound_call_then_text() -> list[ScriptedTurn]:
    return [
        ScriptedTurn(
            increments=[
                ToolCallRequest(call_id="c1", tool_name=BOUND_TOOL, input={"text": "x"})
            ],
            stop_reason="tool-use",
        ),
        ScriptedTurn(increments=[TextIncrement(text="done")]),
    ]


def _host(
    tmp_path: Path, model: _RecordingModel
) -> tuple[LoopPlaneHost, _MarkedAdapter]:
    host = LoopPlaneHost(
        RuntimeConfig(
            model=model,
            tools=(ECHO,),
            storage=StorageConfig(checkpoint_backend="sqlite", root=tmp_path / "s"),
        ),
        working_scope=tmp_path,
    )
    # No host seam marks an adapter yet (that is Phase 3), so register the fake
    # adapter on the host's own gateway with the new keyword.
    adapter = _MarkedAdapter()
    host._assembled.gateway.register_adapter(adapter, workspace_bound_only=True)
    return host, adapter


def _offered(request: ModelRequest) -> set[str]:
    return {descriptor.name for descriptor in request.tools}


# --- host session / resume -------------------------------------------------


async def test_session_without_the_keyword_is_offered_no_marked_tool(
    tmp_path: Path,
) -> None:
    model = _RecordingModel(_text_turns(1))
    host, _ = _host(tmp_path, model)

    async with host.session(_discard) as session:
        await session.submit("hi")

    assert _offered(model.requests[0]) == {"echo"}


async def test_session_opened_bound_is_offered_marked_tools(tmp_path: Path) -> None:
    model = _RecordingModel(_text_turns(1))
    host, _ = _host(tmp_path, model)

    async with host.session(
        _discard, working_scope=tmp_path, workspace_bound=True
    ) as session:
        await session.submit("hi")

    assert _offered(model.requests[0]) == {"echo", BOUND_TOOL}


async def test_resume_without_the_keyword_is_unbound_again(tmp_path: Path) -> None:
    model = _RecordingModel(_text_turns(3))
    host, _ = _host(tmp_path, model)

    async with host.session(
        _discard, working_scope=tmp_path, workspace_bound=True
    ) as session:
        await session.submit("first")
        session_id = session.session_id
    async with host.resume_session(session_id, _discard) as resumed:
        await resumed.submit("second")
    async with host.resume_session(
        session_id, _discard, working_scope=tmp_path, workspace_bound=True
    ) as rebound:
        await rebound.submit("third")

    assert BOUND_TOOL in _offered(model.requests[0])
    # Not checkpointed: the resume without the keyword offers none.
    assert _offered(model.requests[1]) == {"echo"}
    assert BOUND_TOOL in _offered(model.requests[2])


async def test_bound_session_needs_an_explicit_working_scope(tmp_path: Path) -> None:
    """ADR 0023 D3: the fallback scope never grants tools."""
    model = _RecordingModel(_text_turns(2))
    host, _ = _host(tmp_path, model)

    with pytest.raises(ValueError, match="working_scope"):
        async with host.session(_discard, workspace_bound=True):
            pass

    # The host stays reusable after the refusal.
    async with host.session(_discard) as session:
        await session.submit("hi")
        session_id = session.session_id

    with pytest.raises(ValueError, match="working_scope"):
        async with host.resume_session(session_id, _discard, workspace_bound=True):
            pass

    async with host.resume_session(session_id, _discard) as resumed:
        await resumed.submit("again")
    assert len(model.requests) == 2


async def test_one_shot_run_is_unbound(tmp_path: Path) -> None:
    model = _RecordingModel(_bound_call_then_text())
    host, adapter = _host(tmp_path, model)
    events = _Events()

    await host.run("write it", events)

    assert BOUND_TOOL not in _offered(model.requests[0])
    completed = events.first("tool-call-completed")
    assert completed.payload.error is not None
    assert completed.payload.error.reason == WORKSPACE_NOT_BOUND_REASON
    assert adapter.invocations == []


# --- controller ------------------------------------------------------------


def _controller(
    tmp_path: Path,
    *,
    workspace_bound: bool | None,
    gateway: ToolGateway | None = None,
) -> tuple[RuntimeController, str, _MarkedAdapter, _Events]:
    # The DEFAULT decider: the gateway itself must enforce the mark.
    gateway = gateway if gateway is not None else ToolGateway()
    adapter = _MarkedAdapter()
    gateway.register_adapter(adapter, workspace_bound_only=True)
    events = _Events()
    controller = RuntimeController(
        model=ScriptedModel(script=_bound_call_then_text(), context_capacity=100_000),
        gateway=gateway,
        event_sink=events,
    )
    if workspace_bound is None:
        session_id = controller.create_session(working_scope=tmp_path)
    else:
        session_id = controller.create_session(
            working_scope=tmp_path, workspace_bound=workspace_bound
        )
    return controller, session_id, adapter, events


async def test_marked_call_on_an_unbound_run_is_denied_and_nothing_runs(
    tmp_path: Path,
) -> None:
    controller, session_id, adapter, events = _controller(
        tmp_path, workspace_bound=None
    )

    await controller.drive(session_id, [TextBlock(text="write it")])

    assert adapter.invocations == []
    completed = events.first("tool-call-completed")
    assert completed.payload.outcome == "failure"
    assert completed.payload.error is not None
    assert completed.payload.error.category == ErrorCategory.POLICY_DENIAL
    assert completed.payload.error.reason == WORKSPACE_NOT_BOUND_REASON
    assert events.first("run-terminated").payload.reason == "natural-completion"


async def test_marked_call_on_a_bound_run_executes(tmp_path: Path) -> None:
    controller, session_id, adapter, events = _controller(
        tmp_path, workspace_bound=True
    )

    await controller.drive(session_id, [TextBlock(text="write it")])

    assert adapter.invocations == [{"text": "x"}]
    assert events.first("tool-call-completed").payload.outcome == "success"


async def test_a_forked_session_is_unbound(tmp_path: Path) -> None:
    model = _RecordingModel(_text_turns(2))
    gateway = ToolGateway()
    gateway.register_adapter(_MarkedAdapter(), workspace_bound_only=True)
    controller = RuntimeController(
        model=model,
        gateway=gateway,
        event_sink=_discard,
        checkpoint_store=FileCheckpointStore(tmp_path / "store"),
    )
    source = controller.create_session(working_scope=tmp_path, workspace_bound=True)
    await controller.drive(source, [TextBlock(text="hi")])

    fork = await controller.fork_session(source, principal_id=None, source_sequence=1)
    await controller.drive(fork, [TextBlock(text="hi again")])

    assert BOUND_TOOL in _offered(model.requests[0])
    assert BOUND_TOOL not in _offered(model.requests[1])


async def test_recomposed_request_after_compaction_is_filtered(
    tmp_path: Path,
) -> None:
    """The second ``_assemble`` call site (after a summarized proactive
    compaction) filters an unbound run too."""
    summarizer = _RecordingModel(
        [ScriptedTurn(increments=[TextIncrement(text="summary")]) for _ in range(10)]
    )
    model = _RecordingModel(
        [
            ScriptedTurn(
                increments=[TextIncrement(text="a sufficiently long answer " * 6)]
            )
            for _ in range(5)
        ],
        context_capacity=400,
    )
    gateway = ToolGateway()
    gateway.register_adapter(_MarkedAdapter(), workspace_bound_only=True)
    controller = RuntimeController(
        model=model,
        gateway=gateway,
        event_sink=_discard,
        enable_assembly=True,
        assembly_keep_last=2,
        auto_compact_threshold=0.5,
        compaction_summarizer=summarizer,
    )
    session_id = controller.create_session(working_scope=tmp_path)
    for i in range(5):
        await controller.drive(session_id, [TextBlock(text=f"prompt number {i} " * 4)])

    assert summarizer.requests, "no summarized compaction happened"
    assert all(BOUND_TOOL not in _offered(request) for request in model.requests)


class _LegacyGateway(ToolGateway):
    """A host that did not opt in: overrides ``descriptors`` with the
    pre-095 signature (FR-023)."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str | None] = []

    def descriptors(self, principal_id: str | None = None) -> list[ToolDescriptor]:
        self.calls.append(principal_id)
        return super().descriptors(principal_id)


async def test_gateway_override_with_the_old_signature_still_runs(
    tmp_path: Path,
) -> None:
    gateway = _LegacyGateway()
    gateway.register(ECHO.descriptor, ECHO.handler)
    events = _Events()
    controller = RuntimeController(
        model=ScriptedModel(script=_text_turns(1), context_capacity=100_000),
        gateway=gateway,
        event_sink=events,
    )
    session_id = controller.create_session(working_scope=tmp_path)

    await controller.drive(session_id, [TextBlock(text="hi")])

    assert gateway.calls == [None]
    assert events.first("run-terminated").payload.reason == "natural-completion"


async def test_old_signature_override_with_a_marked_tool_filters_by_run(
    tmp_path: Path,
) -> None:
    gateway = _LegacyGateway()
    gateway.register(ECHO.descriptor, ECHO.handler)
    gateway.register_adapter(_MarkedAdapter(), workspace_bound_only=True)
    model = _RecordingModel(_text_turns(2))
    controller = RuntimeController(model=model, gateway=gateway, event_sink=_discard)
    unbound = controller.create_session(working_scope=tmp_path)
    bound = controller.create_session(working_scope=tmp_path, workspace_bound=True)

    await controller.drive(unbound, [TextBlock(text="hi")])
    await controller.drive(bound, [TextBlock(text="hi")])

    assert _offered(model.requests[0]) == {"echo"}
    assert _offered(model.requests[1]) == {"echo", BOUND_TOOL}
    # The override is honoured on both runs.
    assert gateway.calls == [None, None]
