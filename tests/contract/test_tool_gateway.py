"""Contract tests for the Tool Gateway pipeline (contracts/tool-gateway.md).

Asserts undeclared-parameter rejection (FR-022), unknown-tool handling,
per-call timeout (FR-024), the single normalized error shape (FR-025), and
that no execution path exists outside the Gateway (SC-002).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import anyio
import pytest

from loopplane.approval import (
    HumanApproval,
    PolicyAllow,
    PolicyAsk,
    PolicyDeny,
    PolicyVerdict,
)
from loopplane.approval.interactions import InteractionBroker
from loopplane.context import RunContext
from loopplane.errors import ErrorCategory, NormalizedError
from loopplane.events import EventSequencer, RuntimeEvent, ToolCallCompletedEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import WORKSPACE_NOT_BOUND_REASON, ToolGateway
from loopplane.gateway.spi import AdapterOutput
from loopplane.model import (
    OutputBlock,
    TextBlock,
    ToolCallRequest,
    ToolDescriptor,
)

pytestmark = pytest.mark.anyio

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "loopplane"


class _Collector:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)

    @property
    def types(self) -> list[str]:
        return [event.type for event in self.events]


def _emitter(sink: _Collector) -> EventEmitter:
    return EventEmitter(session_id="session-1", sequencer=EventSequencer(), sink=sink)


def _context(tmp_path: Path) -> RunContext:
    return RunContext(session_id="session-1", working_scope=tmp_path)


def _descriptor(name: str = "strict-tool") -> ToolDescriptor:
    return ToolDescriptor(
        name=name,
        description="a tool with a strict schema",
        input_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    )


async def _execute_one(
    gateway: ToolGateway,
    call: ToolCallRequest,
    tmp_path: Path,
    sink: _Collector | None = None,
):
    sink = sink if sink is not None else _Collector()
    results = await gateway.execute_batch(
        [call],
        parallel=False,
        context=_context(tmp_path),
        emitter=_emitter(sink),
    )
    return results[0]


async def test_undeclared_parameter_is_rejected_before_execution(
    tmp_path: Path,
) -> None:
    executed: list[dict[str, object]] = []

    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        executed.append(call_input)
        return [TextBlock(text="ran")]

    gateway = ToolGateway()
    gateway.register(_descriptor(), handler)

    result = await _execute_one(
        gateway,
        ToolCallRequest(
            call_id="c1", tool_name="strict-tool", input={"text": "ok", "sneaky": True}
        ),
        tmp_path,
    )

    assert executed == []
    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == "validation"
    assert "sneaky" in result.error.reason


async def test_schema_violation_is_rejected_before_execution(tmp_path: Path) -> None:
    executed: list[dict[str, object]] = []

    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        executed.append(call_input)
        return [TextBlock(text="ran")]

    gateway = ToolGateway()
    gateway.register(_descriptor(), handler)

    result = await _execute_one(
        gateway,
        ToolCallRequest(call_id="c1", tool_name="strict-tool", input={"text": 42}),
        tmp_path,
    )

    assert executed == []
    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == "validation"


async def test_unknown_tool_yields_an_error_result_not_a_crash(tmp_path: Path) -> None:
    gateway = ToolGateway()

    result = await _execute_one(
        gateway,
        ToolCallRequest(call_id="c1", tool_name="nope", input={}),
        tmp_path,
    )

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == "unknown-tool"
    assert "nope" in result.error.reason


async def test_per_call_timeout_produces_a_normalized_timeout_result(
    tmp_path: Path,
) -> None:
    async def slow_handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        await anyio.sleep(30)
        return [TextBlock(text="too late")]

    async def fast_handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        return [TextBlock(text="fast")]

    gateway = ToolGateway(call_timeout_seconds=0.2)
    gateway.register(_descriptor("slow"), slow_handler)
    gateway.register(_descriptor("fast"), fast_handler)

    sink = _Collector()
    with anyio.fail_after(10):
        result = await _execute_one(
            gateway,
            ToolCallRequest(call_id="c1", tool_name="slow", input={"text": "x"}),
            tmp_path,
            sink,
        )

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == "timeout"
    assert "diagnostic" in sink.types

    # The runtime stays healthy: the same gateway serves the next call.
    follow_up = await _execute_one(
        gateway,
        ToolCallRequest(call_id="c2", tool_name="fast", input={"text": "x"}),
        tmp_path,
    )
    assert follow_up.outcome == "success"


async def test_policy_denial_carries_the_reason_and_its_own_category(
    tmp_path: Path,
) -> None:
    async def deny_everything(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        return PolicyDeny(reason="not today")

    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        return [TextBlock(text="ran")]

    gateway = ToolGateway(decide=deny_everything)
    gateway.register(_descriptor(), handler)

    result = await _execute_one(
        gateway,
        ToolCallRequest(call_id="c1", tool_name="strict-tool", input={"text": "x"}),
        tmp_path,
    )

    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == "policy-denial"
    assert result.error.reason == "not today"


@pytest.mark.parametrize(
    ("verdict", "denied_by"),
    [
        (PolicyDeny(reason="no"), "policy"),
        # Nobody was there to answer: no setting refused the call.
        (PolicyAsk(reason="no"), None),
    ],
)
async def test_only_the_event_says_that_a_policy_refused_the_call(
    verdict: PolicyVerdict, denied_by: str | None, tmp_path: Path
) -> None:
    async def decide(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        return verdict

    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        return [TextBlock(text="ran")]

    collector = _Collector()
    gateway = ToolGateway(decide=decide)
    gateway.register(_descriptor(), handler)
    result = await _execute_one(
        gateway,
        ToolCallRequest(call_id="c1", tool_name="strict-tool", input={"text": "x"}),
        tmp_path,
        collector,
    )

    completed = collector.events[-1]
    assert isinstance(completed, ToolCallCompletedEvent)
    assert completed.payload.denied_by == denied_by
    # The model and the checkpoint get the result as before.
    assert result.error is not None
    assert result.error.model_dump() == {"category": "policy-denial", "reason": "no"}


async def test_every_failure_mode_shares_one_normalized_error_shape(
    tmp_path: Path,
) -> None:
    async def broken_handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        raise ValueError("internal explosion")

    gateway = ToolGateway()
    gateway.register(_descriptor("broken"), broken_handler)

    failures = [
        await _execute_one(
            gateway,
            ToolCallRequest(call_id="c1", tool_name="missing", input={}),
            tmp_path,
        ),
        await _execute_one(
            gateway,
            ToolCallRequest(
                call_id="c2", tool_name="broken", input={"text": "x", "extra": 1}
            ),
            tmp_path,
        ),
        await _execute_one(
            gateway,
            ToolCallRequest(call_id="c3", tool_name="broken", input={"text": "x"}),
            tmp_path,
        ),
    ]

    categories = [f.error.category for f in failures if f.error is not None]
    assert categories == ["unknown-tool", "validation", "execution"]
    for failure in failures:
        assert failure.outcome == "failure"
        assert isinstance(failure.error, NormalizedError)


async def test_raw_internal_errors_never_cross_the_boundary(tmp_path: Path) -> None:
    async def broken_handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        raise ValueError("secret traceback detail")

    gateway = ToolGateway()
    gateway.register(_descriptor("broken"), broken_handler)

    result = await _execute_one(
        gateway,
        ToolCallRequest(call_id="c1", tool_name="broken", input={"text": "x"}),
        tmp_path,
    )

    assert result.outcome == "failure"
    assert isinstance(result.error, NormalizedError)


class _TwoToolAdapter:
    """A minimal adapter describing tools by name (095 workspace-bound tools).

    Records every invocation so a test can prove a denied call never ran."""

    def __init__(self, *names: str, concurrency_safe: bool = False) -> None:
        self._names = names
        self._concurrency_safe = concurrency_safe
        self.invoked: list[str] = []

    def describe(self) -> list[ToolDescriptor]:
        return [
            ToolDescriptor(
                name=name,
                description=name,
                input_schema={"type": "object", "properties": {}},
                concurrency_safe=self._concurrency_safe,
            )
            for name in self._names
        ]

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        self.invoked.append(name)
        yield TextBlock(text=name)

    async def shutdown(self) -> None:
        return None


def _names(descriptors: list[ToolDescriptor]) -> list[str]:
    return [descriptor.name for descriptor in descriptors]


def _bound_context(tmp_path: Path, *, workspace_bound: bool) -> RunContext:
    return RunContext(
        session_id="session-1", working_scope=tmp_path, workspace_bound=workspace_bound
    )


def _call(name: str, call_id: str = "c1") -> ToolCallRequest:
    return ToolCallRequest(call_id=call_id, tool_name=name, input={})


def test_workspace_bound_only_tools_are_left_out_only_for_an_unbound_listing() -> None:
    """095 FR-002/FR-022/FR-023: an adapter registered with
    ``workspace_bound_only=True`` marks every tool it describes.
    ``descriptors_for(workspace_bound=False)`` leaves marked tools out;
    ``descriptors()`` is unchanged and lists everything."""
    gateway = ToolGateway()

    async def handler(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        return [TextBlock(text="ran")]

    gateway.register(_descriptor("plain-handler"), handler)
    gateway.register_adapter(_TwoToolAdapter("plain-a"))
    gateway.register_adapter(
        _TwoToolAdapter("bound-read", "bound-write"), workspace_bound_only=True
    )

    everything = ["plain-handler", "plain-a", "bound-read", "bound-write"]
    assert _names(gateway.descriptors()) == everything
    assert _names(gateway.descriptors_for(workspace_bound=True)) == everything
    assert _names(gateway.descriptors_for(workspace_bound=False)) == [
        "plain-handler",
        "plain-a",
    ]


async def test_descriptors_for_keeps_principal_scoped_tools() -> None:
    gateway = ToolGateway()
    gateway.register_adapter(_TwoToolAdapter("plain-a"))
    gateway.register_adapter(_TwoToolAdapter("bound-a"), workspace_bound_only=True)
    await gateway.replace_scoped_adapter("alice", "a1", _TwoToolAdapter("scoped-a"))

    assert _names(gateway.descriptors_for("alice", workspace_bound=False)) == [
        "plain-a",
        "scoped-a",
    ]
    assert gateway.descriptors_for(
        "alice", workspace_bound=True
    ) == gateway.descriptors("alice")


async def test_scoped_adapter_cannot_take_a_marked_shared_name() -> None:
    gateway = ToolGateway()
    gateway.register_adapter(_TwoToolAdapter("bound-a"), workspace_bound_only=True)

    with pytest.raises(ValueError, match="conflicts with shared registry"):
        await gateway.replace_scoped_adapter("alice", "a1", _TwoToolAdapter("bound-a"))


async def test_marked_call_is_denied_on_an_unbound_run_with_the_default_decider(
    tmp_path: Path,
) -> None:
    """095 ADR 0023 D3: the gateway itself enforces the mark; no decider is
    needed for an unbound run to be refused."""
    gateway = ToolGateway()
    adapter = _TwoToolAdapter("bound-write")
    gateway.register_adapter(adapter, workspace_bound_only=True)
    sink = _Collector()

    [denied] = await gateway.execute_batch(
        [_call("bound-write")],
        parallel=False,
        context=_bound_context(tmp_path, workspace_bound=False),
        emitter=_emitter(sink),
    )

    assert denied.outcome == "failure"
    assert denied.error is not None
    assert denied.error.category == ErrorCategory.POLICY_DENIAL
    assert denied.error.reason == WORKSPACE_NOT_BOUND_REASON
    assert str(tmp_path) not in denied.error.reason
    assert adapter.invoked == []
    assert "approval-requested" not in sink.types

    [ran] = await gateway.execute_batch(
        [_call("bound-write", "c2")],
        parallel=False,
        context=_bound_context(tmp_path, workspace_bound=True),
        emitter=_emitter(_Collector()),
    )
    assert ran.outcome == "success"
    assert adapter.invoked == ["bound-write"]


async def test_unbound_denial_precedes_the_decider(tmp_path: Path) -> None:
    consulted: list[str] = []

    async def spy(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        consulted.append(call.tool_name)
        return PolicyAllow()

    gateway = ToolGateway(decide=spy)
    gateway.register_adapter(_TwoToolAdapter("bound-write"), workspace_bound_only=True)
    gateway.register_adapter(_TwoToolAdapter("plain-a"))
    context = _bound_context(tmp_path, workspace_bound=False)

    results = await gateway.execute_batch(
        [_call("bound-write"), _call("plain-a", "c2")],
        parallel=False,
        context=context,
        emitter=_emitter(_Collector()),
    )

    assert [result.outcome for result in results] == ["failure", "success"]
    # The marked call never reached the decider; the unmarked one took the old path.
    assert consulted == ["plain-a"]


async def test_unbound_denial_precedes_any_approval_request(tmp_path: Path) -> None:
    gateway = ToolGateway(decide=HumanApproval())
    adapter = _TwoToolAdapter("bound-write")
    gateway.register_adapter(adapter, workspace_bound_only=True)
    sink = _Collector()
    emitter = _emitter(sink)
    broker = InteractionBroker(emitter=emitter)
    broker.attach_reviewer()
    context = _bound_context(tmp_path, workspace_bound=False)
    context.interactions = broker

    # Without the gateway check this would park on a reviewer forever.
    with anyio.fail_after(5):
        [result] = await gateway.execute_batch(
            [_call("bound-write")], parallel=False, context=context, emitter=emitter
        )

    assert result.error is not None
    assert result.error.reason == WORKSPACE_NOT_BOUND_REASON
    assert "approval-requested" not in sink.types
    assert adapter.invoked == []


async def test_a_denied_marked_call_does_not_stop_its_parallel_batch(
    tmp_path: Path,
) -> None:
    gateway = ToolGateway()
    marked = _TwoToolAdapter("bound-read", concurrency_safe=True)
    plain = _TwoToolAdapter("plain-a", "plain-b", concurrency_safe=True)
    gateway.register_adapter(marked, workspace_bound_only=True)
    gateway.register_adapter(plain)

    results = await gateway.execute_batch(
        [_call("plain-a", "c1"), _call("bound-read", "c2"), _call("plain-b", "c3")],
        parallel=True,
        context=_bound_context(tmp_path, workspace_bound=False),
        emitter=_emitter(_Collector()),
    )

    assert [(r.call_id, r.outcome) for r in results] == [
        ("c1", "success"),
        ("c2", "failure"),
        ("c3", "success"),
    ]
    assert results[1].error is not None
    assert results[1].error.reason == WORKSPACE_NOT_BOUND_REASON
    assert marked.invoked == []
    assert sorted(plain.invoked) == ["plain-a", "plain-b"]


def test_no_execution_path_outside_the_gateway() -> None:
    """SC-002 structural audit: only the Gateway calls adapter/handler
    invocation, and the loop/controller never import tool sources.

    078 T009: also scan ``apps/desktop/sidecar/**`` so Desktop adaptation
    cannot grow a parallel invoke path outside the Tool Gateway.
    """
    offenders: list[str] = []
    for path in SRC_ROOT.rglob("*.py"):
        relative = path.relative_to(SRC_ROOT).as_posix()
        if relative.startswith("gateway/"):
            continue
        source = path.read_text("utf-8")
        if ".invoke(" in source or ".handler(" in source:
            offenders.append(relative)
    assert offenders == []

    for component in ("loop", "controller"):
        for path in (SRC_ROOT / component).rglob("*.py"):
            source = path.read_text("utf-8")
            assert "loopplane.tools" not in source, path
            assert "loopplane.adapters" not in source, path

    sidecar_root = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
    if sidecar_root.is_dir():
        for path in sidecar_root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")
            assert ".invoke(" not in source, path
            assert ".handler(" not in source, path
            assert "loopplane.tools" not in source, path
