"""Contract tests for the optional tool precheck and the stages around the
approval (ADR 0024 D1, D3, D4).

A precheck runs only between the reviewer check and the request, and a refusal,
an exception, a timeout or a cancel in it ends the call exactly as the same
outcome of ``invoke`` does.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import anyio
import pytest

from loopplane.approval import (
    HumanApproval,
    InteractionBroker,
    PolicyAllow,
    PolicyDecider,
    PolicyDeny,
    PolicyVerdict,
)
from loopplane.context import RunContext
from loopplane.errors import ErrorCategory
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import (
    WORKSPACE_NOT_BOUND_REASON,
    ErrorOutput,
    ToolAdapter,
    ToolGateway,
    ToolPrecheck,
    allow_all,
)
from loopplane.gateway.spi import AdapterOutput
from loopplane.governance import all_of, deny, safe_failure
from loopplane.hooks import HookRegistry, LifecyclePoint, ToolGateModify
from loopplane.hooks.dispatcher import HookDispatcher
from loopplane.model import (
    TextBlock,
    ToolCallRequest,
    ToolDescriptor,
    ToolResultBlock,
)

pytestmark = pytest.mark.anyio

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "loopplane"

_Check = Callable[[RunContext], Awaitable[ErrorOutput | None]]


async def _no_objection(context: RunContext) -> ErrorOutput | None:
    return None


class _PlainAdapter:
    """One tool, no precheck. ``check`` decides how its execution ends."""

    def __init__(self, check: _Check = _no_objection) -> None:
        self._check = check
        self.stages: list[tuple[str, dict[str, object]]] = []

    def describe(self) -> list[ToolDescriptor]:
        return [
            ToolDescriptor(
                name="tool",
                description="d",
                input_schema={
                    "type": "object",
                    "properties": {"value": {}},
                    "required": ["value"],
                },
            )
        ]

    async def invoke(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> AsyncIterator[AdapterOutput]:
        self.stages.append(("invoke", call_input))
        refusal = await self._check(context)
        yield refusal if refusal is not None else TextBlock(text="ran")

    async def shutdown(self) -> None:
        return None


class _PrecheckedAdapter(_PlainAdapter):
    """The same tool; ``check`` decides how its precheck ends instead."""

    def __init__(self, check: _Check = _no_objection) -> None:
        super().__init__()
        self._precheck = check

    async def precheck(
        self, name: str, call_input: dict[str, object], context: RunContext
    ) -> ErrorOutput | None:
        self.stages.append(("precheck", call_input))
        return await self._precheck(context)


class _Outcome:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []
        self.hook_failures: list[tuple[str, str]] = []
        self.result: ToolResultBlock | None = None

    @property
    def types(self) -> list[str]:
        return [event.type for event in self.events]

    @property
    def diagnostics(self) -> list[object]:
        return [event.payload for event in self.events if event.type == "diagnostic"]


async def _run(
    adapter: _PlainAdapter,
    scope: Path,
    *,
    decide: PolicyDecider | None = None,
    registry: HookRegistry | None = None,
    reviewer: bool = True,
    value: object = 1,
    workspace_bound_only: bool = False,
) -> _Outcome:
    """One call; a request is answered with a yes. ``after_tool_failure`` is
    recorded."""
    outcome = _Outcome()

    async def sink(event: RuntimeEvent) -> None:
        outcome.events.append(event)
        if event.type == "approval-requested":
            broker.resolve_approval(
                event.payload.request_id, decision="allow", scope="once"
            )

    registry = registry if registry is not None else HookRegistry()
    registry.register(
        LifecyclePoint.after_tool_failure,
        lambda p: outcome.hook_failures.append((p.error_category, p.reason)),
    )
    emitter = EventEmitter(session_id="s", sequencer=EventSequencer(), sink=sink)
    broker = InteractionBroker(emitter=emitter)
    if reviewer:
        broker.attach_reviewer()
    gateway = ToolGateway(
        decide=decide if decide is not None else HumanApproval(),
        call_timeout_seconds=0.2,
        hooks=HookDispatcher(registry),
    )
    gateway.register_adapter(adapter, workspace_bound_only=workspace_bound_only)
    with anyio.fail_after(10):
        [outcome.result] = await gateway.execute_batch(
            [ToolCallRequest(call_id="c1", tool_name="tool", input={"value": value})],
            parallel=False,
            context=RunContext(
                session_id="s", working_scope=scope, interactions=broker
            ),
            emitter=emitter,
        )
    return outcome


def test_the_precheck_is_a_protocol_of_its_own() -> None:
    assert isinstance(_PlainAdapter(), ToolAdapter)
    assert not isinstance(_PlainAdapter(), ToolPrecheck)
    assert isinstance(_PrecheckedAdapter(), ToolPrecheck)


async def test_an_asked_call_is_prechecked_then_requested_then_run(
    tmp_path: Path,
) -> None:
    adapter = _PrecheckedAdapter()

    outcome = await _run(adapter, tmp_path)

    assert outcome.types == [
        "tool-call-started",
        "approval-requested",
        "approval-resolved",
        "tool-call-completed",
    ]
    assert [stage for stage, _ in adapter.stages] == ["precheck", "invoke"]
    assert outcome.result is not None and outcome.result.outcome == "success"


async def test_with_no_reviewer_the_call_is_denied_and_nothing_is_prechecked(
    tmp_path: Path,
) -> None:
    adapter = _PrecheckedAdapter()

    outcome = await _run(adapter, tmp_path, reviewer=False)

    assert outcome.result is not None and outcome.result.error is not None
    assert outcome.result.error.category == ErrorCategory.POLICY_DENIAL
    assert outcome.result.error.reason == "no reviewer available"
    assert adapter.stages == []
    assert outcome.hook_failures == []


async def test_a_call_no_policy_asks_about_runs_no_precheck(tmp_path: Path) -> None:
    adapter = _PrecheckedAdapter()

    outcome = await _run(adapter, tmp_path, decide=allow_all)

    assert [stage for stage, _ in adapter.stages] == ["invoke"]
    assert outcome.types == ["tool-call-started", "tool-call-completed"]


async def _refuse(context: RunContext) -> ErrorOutput | None:
    return ErrorOutput(category=ErrorCategory.VALIDATION, message="cannot run")


async def _raise(context: RunContext) -> ErrorOutput | None:
    raise ValueError("private detail")


async def _hang(context: RunContext) -> ErrorOutput | None:
    await anyio.sleep_forever()
    return None


async def _cancelled(context: RunContext) -> ErrorOutput | None:
    context.cancellation.set()
    await anyio.sleep_forever()
    return None


@pytest.mark.parametrize(
    ("ending", "category", "reason"),
    [
        (_refuse, "validation", "cannot run"),
        (_raise, "execution", "tool execution failed: tool"),
        (_hang, "timeout", "tool exceeded its 0.2s execution time limit"),
        (_cancelled, "execution", "cancelled before the tool finished"),
    ],
)
async def test_a_precheck_that_does_not_pass_ends_the_call_as_invoke_would(
    tmp_path: Path, ending: _Check, category: str, reason: str
) -> None:
    executed = await _run(_PlainAdapter(ending), tmp_path, decide=allow_all)
    adapter = _PrecheckedAdapter(ending)

    refused = await _run(adapter, tmp_path)

    assert [stage for stage, _ in adapter.stages] == ["precheck"]
    assert "approval-requested" not in refused.types
    assert refused.hook_failures == [(category, reason)]
    assert refused.result == executed.result
    assert refused.hook_failures == executed.hook_failures
    assert refused.diagnostics == executed.diagnostics


async def test_a_combinator_that_knows_only_allow_and_deny_refuses_an_ask(
    tmp_path: Path,
) -> None:
    """D3: an embedder's own combinator never runs an asked call unapproved."""

    async def only_allow_and_deny(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        verdict = await HumanApproval()(call, descriptor, context, emitter)
        if isinstance(verdict, PolicyDeny):
            return PolicyDeny(reason=verdict.reason)
        return PolicyAllow()

    adapter = _PrecheckedAdapter()
    outcome = await _run(adapter, tmp_path, decide=only_allow_and_deny)

    assert outcome.result is not None and outcome.result.error is not None
    assert outcome.result.error.reason == "no reviewer available"
    assert "approval-requested" not in outcome.types
    assert adapter.stages == []


async def test_a_policy_that_raises_after_an_ask_refuses_without_asking(
    tmp_path: Path,
) -> None:
    async def broken(*_args: object) -> PolicyVerdict:
        raise RuntimeError("policy exploded")

    adapter = _PrecheckedAdapter()
    outcome = await _run(
        adapter, tmp_path, decide=safe_failure(all_of(HumanApproval(), broken))
    )

    assert outcome.result is not None and outcome.result.error is not None
    assert outcome.result.error.reason == "policy error"
    assert "approval-requested" not in outcome.types
    assert adapter.stages == []


async def test_every_stage_after_the_hook_sees_the_input_the_hook_wrote(
    tmp_path: Path,
) -> None:
    judged: list[object] = []

    async def judge(
        call: ToolCallRequest,
        descriptor: ToolDescriptor,
        context: RunContext,
        emitter: EventEmitter,
    ) -> PolicyVerdict:
        judged.append(call.input)
        return await HumanApproval()(call, descriptor, context, emitter)

    registry = HookRegistry()
    registry.register(
        LifecyclePoint.before_tool_use, lambda _p: ToolGateModify(input={"value": 2})
    )
    adapter = _PrecheckedAdapter()

    outcome = await _run(adapter, tmp_path, decide=judge, registry=registry)

    assert judged == [{"value": 2}]
    assert adapter.stages == [("precheck", {"value": 2}), ("invoke", {"value": 2})]
    [requested] = [e for e in outcome.events if e.type == "approval-requested"]
    assert requested.payload.effective_input == {"value": 2}


async def test_a_hook_that_keeps_its_input_cannot_change_an_approved_call(
    tmp_path: Path,
) -> None:
    """The hook hands over a nested value and changes it after the person said yes
    to the first one."""
    kept: dict[str, object] = {"to": "approved"}

    def rewrite(_payload: object) -> ToolGateModify:
        return ToolGateModify(input={"value": kept})

    async def change_it(context: RunContext) -> ErrorOutput | None:
        kept["to"] = "changed"
        return None

    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, rewrite)
    adapter = _PrecheckedAdapter(change_it)

    outcome = await _run(adapter, tmp_path, registry=registry)

    [requested] = [e for e in outcome.events if e.type == "approval-requested"]
    assert requested.payload.effective_input == {"value": {"to": "approved"}}
    assert adapter.stages[-1] == ("invoke", {"value": {"to": "approved"}})


async def test_a_hook_that_edits_the_payload_in_place_changes_nothing(
    tmp_path: Path,
) -> None:
    """Only a returned ``ToolGateModify`` changes the input; anything else would run
    an input the request does not show."""

    def edit(payload: object) -> None:
        payload.input["value"]["to"] = "edited"  # type: ignore[attr-defined]

    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, edit)
    adapter = _PlainAdapter()

    outcome = await _run(adapter, tmp_path, registry=registry, value={"to": "original"})

    [requested] = [e for e in outcome.events if e.type == "approval-requested"]
    assert requested.payload.effective_input is None
    assert adapter.stages == [("invoke", {"value": {"to": "original"}})]


async def test_the_workspace_bound_denial_comes_before_the_hook(
    tmp_path: Path,
) -> None:
    fired: list[object] = []
    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, fired.append)

    outcome = await _run(
        _PlainAdapter(), tmp_path, registry=registry, workspace_bound_only=True
    )

    assert outcome.result is not None and outcome.result.error is not None
    assert outcome.result.error.reason == WORKSPACE_NOT_BOUND_REASON
    assert fired == []


async def test_the_hook_also_fires_for_a_call_the_policy_refuses(
    tmp_path: Path,
) -> None:
    async def deny_all(*_args: object) -> PolicyVerdict:
        return deny("no")

    fired: list[object] = []
    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, fired.append)

    outcome = await _run(_PlainAdapter(), tmp_path, decide=deny_all, registry=registry)

    assert len(fired) == 1
    assert outcome.result is not None and outcome.result.error is not None
    assert outcome.result.error.reason == "no"
    assert outcome.hook_failures == []


def test_no_precheck_is_called_outside_the_gateway() -> None:
    offenders = [
        path.relative_to(SRC_ROOT).as_posix()
        for path in SRC_ROOT.rglob("*.py")
        if ".precheck(" in path.read_text("utf-8")
    ]
    assert offenders == ["gateway/gateway.py"]
