"""ADR 0024: the approval comes last, on the input that will run (#44, #45), and
nothing that happens during it can change that input or end the run (#117).

The first half drives a real :class:`LoopPlaneHost`, so the policies are the ones
the host composes. The second half drives a ``ToolGateway`` with a hook, because
the host configuration takes no hook registry.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.approval import (
    ApprovalResolution,
    HumanApproval,
    InteractionBroker,
    PermissionRule,
    PolicyAsk,
    PolicyDecider,
)
from loopplane.context import RunContext
from loopplane.errors import ErrorCategory
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.gateway import ToolGateway
from loopplane.governance import (
    PermissionRuleSet,
    PermissionRuleSpec,
    all_of,
    rule_dsl_policy,
    safe_failure,
)
from loopplane.hooks import (
    HookRegistry,
    LifecyclePoint,
    ToolGateDecision,
    ToolGateModify,
)
from loopplane.hooks.dispatcher import HookDispatcher
from loopplane.hooks.points import BeforeToolUsePayload
from loopplane.host import ApprovalPolicy, LoopPlaneHost, RuntimeConfig
from loopplane.host.config import WorkspaceToolsConfig
from loopplane.host.host import ApprovalDecision
from loopplane.model import (
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    ToolCallRequest,
    ToolDescriptor,
    ToolResultBlock,
)
from loopplane.tools.internal import InternalToolAdapter

pytestmark = pytest.mark.anyio

_ASK_EVERYTHING = ApprovalPolicy(default="ask")


def _internal_tools(**overrides: Any) -> dict[str, Any]:
    return {
        "tool_adapters": (InternalToolAdapter(),),
        "approval": _ASK_EVERYTHING,
        **overrides,
    }


# How a host offers a write that asks: the built-in adapter under an approval
# policy, or the desktop's workspace tools under their fixed rules.
_COMPOSITIONS: dict[str, Callable[[], dict[str, Any]]] = {
    "approval-policy": _internal_tools,
    "workspace-tools": lambda: {"workspace_tools": WorkspaceToolsConfig()},
}


@pytest.fixture(params=sorted(_COMPOSITIONS))
def composition(request: pytest.FixtureRequest) -> dict[str, Any]:
    return _COMPOSITIONS[request.param]()


@pytest.fixture
def scope(tmp_path: Path) -> Path:
    folder = tmp_path / "scope"
    folder.mkdir()
    (folder / "notes.txt").write_bytes(b"first\n")
    return folder


class _Run:
    """The events of one host run, and an approver that always says yes."""

    def __init__(self, while_asking: Callable[[], None] | None = None) -> None:
        self.events: list[RuntimeEvent] = []
        self._while_asking = while_asking

    async def record(self, event: RuntimeEvent) -> None:
        self.events.append(event)

    async def approve(self, payload: object) -> ApprovalDecision:
        if self._while_asking is not None:
            self._while_asking()
        return ApprovalDecision(allow=True)

    @property
    def asked(self) -> list[str]:
        return [
            event.payload.tool_name
            for event in self.events
            if event.type == "approval-requested"
        ]

    def completed(self, call_id: str) -> Any:
        return next(
            event.payload
            for event in self.events
            if event.type == "tool-call-completed" and event.payload.call_id == call_id
        )


async def _drive(
    config: dict[str, Any],
    scope: Path,
    *calls: tuple[str, dict[str, object]],
    while_asking: Callable[[], None] | None = None,
) -> _Run:
    """One tool call per turn (``c1``, ``c2``, ...), then a closing turn."""
    script = [
        ScriptedTurn(
            increments=[
                ToolCallRequest(call_id=f"c{index}", tool_name=name, input=call_input)
            ],
            stop_reason="tool-use",
        )
        for index, (name, call_input) in enumerate(calls, start=1)
    ]
    script.append(ScriptedTurn(increments=[TextIncrement(text="done")]))
    host = LoopPlaneHost(
        RuntimeConfig(
            model=ScriptedModel(script=script, context_capacity=100_000), **config
        ),
        working_scope=scope,
    )
    run = _Run(while_asking)
    async with host.session(
        run.record,
        on_approval=run.approve,
        working_scope=scope,
        workspace_bound=True,
    ) as session:
        await session.submit("go")
    return run


# --- #44: a call that cannot run is refused without a question -----------------


async def test_a_write_outside_the_folder_is_refused_without_asking(
    composition: dict[str, Any], scope: Path
) -> None:
    run = await _drive(
        composition, scope, ("write_file", {"path": "../out.txt", "content": "x"})
    )

    assert run.asked == []
    refused = run.completed("c1")
    assert refused.error.category == ErrorCategory.VALIDATION
    assert refused.error.reason == "path resolves outside the working scope"
    assert not (scope.parent / "out.txt").exists()


@pytest.mark.parametrize("pattern", ["../*", "nosuch/../../*", "/etc/*"])
async def test_a_glob_pattern_outside_the_folder_is_refused_without_asking(
    scope: Path, pattern: str
) -> None:
    """#118: the pattern can leave the folder just as `path` can."""
    run = await _drive(_internal_tools(), scope, ("glob_files", {"pattern": pattern}))

    assert run.asked == []
    refused = run.completed("c1")
    assert refused.error.category == ErrorCategory.VALIDATION
    assert refused.error.reason == "path resolves outside the working scope"


async def test_a_glob_pattern_inside_the_folder_still_asks(scope: Path) -> None:
    run = await _drive(_internal_tools(), scope, ("glob_files", {"pattern": "*.txt"}))

    assert run.asked == ["glob_files"]
    assert run.completed("c1").outcome == "success"


async def test_a_stale_write_is_refused_without_asking(
    composition: dict[str, Any], scope: Path
) -> None:
    run = await _drive(
        composition, scope, ("write_file", {"path": "notes.txt", "content": "second"})
    )

    assert run.asked == []
    refused = run.completed("c1")
    assert refused.error.category == ErrorCategory.VALIDATION
    assert refused.error.reason == (
        "stale write rejected: notes.txt exists but was not read in this session"
    )
    assert (scope / "notes.txt").read_bytes() == b"first\n"


async def test_a_write_in_plan_mode_is_refused_without_asking(scope: Path) -> None:
    run = await _drive(
        _internal_tools(plan_mode=True),
        scope,
        ("write_file", {"path": "new.txt", "content": "x"}),
    )

    assert run.asked == []
    refused = run.completed("c1")
    assert refused.error.category == ErrorCategory.POLICY_DENIAL
    assert refused.error.reason == (
        "plan mode is active: 'write_file' is not a read-only tool"
    )
    assert not (scope / "new.txt").exists()


async def test_a_write_that_can_run_still_asks_and_is_written(
    composition: dict[str, Any], scope: Path
) -> None:
    run = await _drive(
        composition, scope, ("write_file", {"path": "new.txt", "content": "x"})
    )

    assert run.asked == ["write_file"]
    assert run.completed("c1").outcome == "success"
    assert (scope / "new.txt").read_bytes() == b"x"


async def test_a_file_changed_while_the_person_decides_is_not_overwritten(
    composition: dict[str, Any], scope: Path
) -> None:
    """D6: the precheck passed, but execution checks again."""
    config = dict(composition)
    if "approval" in config:
        config["approval"] = ApprovalPolicy(
            allow=frozenset({"read_file"}), default="ask"
        )

    def someone_else_saves() -> None:
        (scope / "notes.txt").write_bytes(b"theirs\n")

    run = await _drive(
        config,
        scope,
        ("read_file", {"path": "notes.txt"}),
        ("write_file", {"path": "notes.txt", "content": "second"}),
        while_asking=someone_else_saves,
    )

    assert run.asked == ["write_file"]
    refused = run.completed("c2")
    assert refused.error.category == ErrorCategory.VALIDATION
    assert "changed since it was last read" in refused.error.reason
    assert (scope / "notes.txt").read_bytes() == b"theirs\n"


async def test_two_policies_that_ask_raise_one_request(scope: Path) -> None:
    run = await _drive(
        _internal_tools(permission_rules=PermissionRuleSet(default="ask")),
        scope,
        ("write_file", {"path": "new.txt", "content": "x"}),
    )

    assert run.asked == ["write_file"]
    assert run.completed("c1").outcome == "success"


# --- #45: the person approves the input that runs -------------------------------


def _rewrite_to(**changes: object) -> HookRegistry:
    def rewrite(payload: BeforeToolUsePayload) -> ToolGateDecision:
        return ToolGateModify(input={**payload.input, **changes})

    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, rewrite)
    return registry


async def _call_with_hook(
    registry: HookRegistry | None,
    decide: PolicyDecider,
    scope: Path,
    call_input: dict[str, object],
) -> tuple[ToolResultBlock, list[RuntimeEvent]]:
    """One ``write_file`` call; every approval request is answered with a yes."""
    events: list[RuntimeEvent] = []

    async def sink(event: RuntimeEvent) -> None:
        events.append(event)
        if event.type == "approval-requested":
            assert broker.resolve_approval(
                event.payload.request_id, decision="allow", scope="once"
            )

    emitter = EventEmitter(session_id="s", sequencer=EventSequencer(), sink=sink)
    broker = InteractionBroker(emitter=emitter)
    broker.attach_reviewer()
    gateway = ToolGateway(
        decide=decide, hooks=HookDispatcher(registry) if registry else None
    )
    gateway.register_adapter(InternalToolAdapter())
    [result] = await gateway.execute_batch(
        [ToolCallRequest(call_id="c1", tool_name="write_file", input=call_input)],
        parallel=False,
        context=RunContext(session_id="s", working_scope=scope, interactions=broker),
        emitter=emitter,
    )
    return result, events


def _requests(events: list[RuntimeEvent]) -> list[Any]:
    return [event.payload for event in events if event.type == "approval-requested"]


async def test_the_request_shows_the_input_a_hook_wrote_and_that_input_runs(
    scope: Path,
) -> None:
    result, events = await _call_with_hook(
        _rewrite_to(content="from the hook"),
        HumanApproval(),
        scope,
        {"path": "new.txt", "content": "from the model"},
    )

    [request] = _requests(events)
    assert request.input_summary == "path='new.txt', content='from the hook'"
    assert request.effective_input == {"path": "new.txt", "content": "from the hook"}
    assert result.outcome == "success"
    assert result.call_id == "c1"
    assert (scope / "new.txt").read_text("utf-8") == "from the hook"


async def test_a_hook_cannot_rewrite_a_call_past_a_rule_that_denies_it(
    scope: Path,
) -> None:
    rules = rule_dsl_policy(
        PermissionRuleSet(
            rules=(
                PermissionRuleSpec(
                    tool="write_file", match={"path": "secrets/*"}, decision="deny"
                ),
            )
        )
    )

    result, events = await _call_with_hook(
        _rewrite_to(path="secrets/key.txt"),
        all_of(rules, HumanApproval()),
        scope,
        {"path": "new.txt", "content": "x"},
    )

    assert result.error is not None
    assert result.error.category == ErrorCategory.POLICY_DENIAL
    assert result.error.reason == "tool 'write_file' denied by permission rule"
    assert _requests(events) == []
    assert not (scope / "secrets").exists()


async def test_an_unchanged_input_leaves_effective_input_empty(scope: Path) -> None:
    """No hook, and a hook that rewrites to the same input, both leave it null."""
    for registry in (None, _rewrite_to()):
        _, events = await _call_with_hook(
            registry, HumanApproval(), scope, {"path": "new.txt", "content": "x"}
        )
        [request] = _requests(events)
        assert request.effective_input is None
        assert request.input_summary == "path='new.txt', content='x'"
        (scope / "new.txt").unlink()


# --- #117: the round-trip cannot change the call, and its failure is a refusal ---

_ASKING_POLICIES: dict[str, PolicyDecider] = {
    "human-approval": HumanApproval(),
    "rules": rule_dsl_policy(PermissionRuleSet(default="ask")),
}
_ASKING_POLICIES |= {
    "all-of": all_of(*_ASKING_POLICIES.values()),
    "safe-failure": safe_failure(_ASKING_POLICIES["rules"]),
}


class _Recorder:
    """A gateway with two tools that take any input: ``edit``, which asks, and
    ``free``, which a rule allows. ``on_request`` is host code that runs while the
    approval waits; without one, every request is answered with a yes."""

    def __init__(
        self,
        registry: HookRegistry | None = None,
        *,
        on_request: Callable[[RuntimeEvent], None] | None = None,
    ) -> None:
        self.events: list[RuntimeEvent] = []
        self.ran: list[dict[str, object]] = []
        self._on_request = on_request
        self.emitter = EventEmitter(
            session_id="s", sequencer=EventSequencer(), sink=self._record
        )
        self.broker: Any = InteractionBroker(emitter=self.emitter)
        self.broker.attach_reviewer()
        self._gateway = ToolGateway(
            decide=HumanApproval(
                rules=[PermissionRule(matcher="free", effect="allow", scope="project")]
            ),
            hooks=HookDispatcher(registry) if registry else None,
        )
        for name in ("edit", "free"):
            self._gateway.register(
                ToolDescriptor(
                    name=name, description="d", input_schema={"type": "object"}
                ),
                self._run,
            )

    async def _record(self, event: RuntimeEvent) -> None:
        self.events.append(event)
        if event.type == "approval-requested":
            if self._on_request is not None:
                self._on_request(event)
            else:
                self.allow(event)

    async def _run(
        self, call_input: dict[str, object], context: RunContext
    ) -> list[TextBlock]:
        self.ran.append(deepcopy(call_input))
        return [TextBlock(text="ok")]

    def allow(self, event: Any) -> None:
        assert self.broker.resolve_approval(
            event.payload.request_id, decision="allow", scope="once"
        )

    def of_type(self, event_type: str) -> list[Any]:
        return [event.payload for event in self.events if event.type == event_type]

    async def call(
        self,
        *names: str,
        call_input: dict[str, object] | None = None,
        parallel: bool = False,
        context: RunContext | None = None,
    ) -> Sequence[ToolResultBlock]:
        return await self._gateway.execute_batch(
            [
                ToolCallRequest(
                    call_id=f"c{index}",
                    tool_name=name,
                    input=deepcopy(call_input) if call_input else {},
                )
                for index, name in enumerate(names, start=1)
            ],
            parallel=parallel,
            context=context or self.context(),
            emitter=self.emitter,
        )

    def context(self) -> RunContext:
        return RunContext(
            session_id="s", working_scope=Path("."), interactions=self.broker
        )


def _assert_refused(result: ToolResultBlock) -> None:
    assert result.outcome == "failure"
    assert result.error is not None
    assert result.error.category == ErrorCategory.POLICY_DENIAL
    # The desktop translates this refusal by its exact text.
    assert result.error.reason == "approval handler raised"


async def test_editing_the_request_in_place_does_not_change_the_call() -> None:
    def edit_and_allow(event: Any) -> None:
        event.payload.effective_input["edits"][0]["text"] = "unapproved"
        event.payload.effective_input["edits"].append("unapproved")
        run.allow(event)

    run = _Recorder(
        _rewrite_to(edits=[{"text": "from the hook"}]), on_request=edit_and_allow
    )

    [result] = await run.call("edit")

    assert result.outcome == "success"
    assert run.ran == [{"edits": [{"text": "from the hook"}]}]


@pytest.mark.parametrize("parallel", [False, True])
async def test_editing_a_kept_started_event_does_not_change_the_call(
    parallel: bool,
) -> None:
    def edit_and_allow(event: Any) -> None:
        for started in run.of_type("tool-call-started"):
            started.input["edits"][0]["text"] = "unapproved"
        run.allow(event)

    run = _Recorder(on_request=edit_and_allow)
    shown: dict[str, object] = {"edits": [{"text": "from the model"}]}

    results = await run.call("edit", "edit", call_input=shown, parallel=parallel)

    assert [result.outcome for result in results] == ["success", "success"]
    assert run.ran == [shown, shown]


async def test_two_hooks_on_one_call_show_the_input_that_runs() -> None:
    """One hook edits the payload in place, the other returns a modification."""

    def edit_in_place(payload: BeforeToolUsePayload) -> None:
        payload.input["edits"][0]["text"] = "edited in place"  # type: ignore[index]

    registry = HookRegistry()
    registry.register(LifecyclePoint.before_tool_use, edit_in_place)
    registry.register(
        LifecyclePoint.before_tool_use,
        lambda payload: ToolGateModify(input={**payload.input, "added": ["x"]}),
    )
    run = _Recorder(registry)

    [result] = await run.call("edit", call_input={"edits": [{"text": "model"}]})

    assert result.outcome == "success"
    [request] = run.of_type("approval-requested")
    assert request.effective_input == run.ran[0]
    assert run.ran == [{"edits": [{"text": "edited in place"}], "added": ["x"]}]


class _OlderBroker:
    """A replacement broker from before ``effective_input`` (ADR 0024 D7)."""

    reviewer_attached = True

    async def request_approval(
        self, *, call_id: str, tool_name: str, input_summary: str
    ) -> ApprovalResolution:
        raise AssertionError("cannot be called with effective_input")


@pytest.mark.parametrize("parallel", [False, True])
async def test_a_broker_that_raises_refuses_that_call_only(parallel: bool) -> None:
    tool_failures: list[object] = []
    registry = HookRegistry()
    registry.register(LifecyclePoint.after_tool_failure, tool_failures.append)
    run = _Recorder(registry)
    run.broker = _OlderBroker()

    refused, sibling = await run.call("edit", "free", parallel=parallel)

    _assert_refused(refused)
    assert sibling.outcome == "success"
    assert len(run.ran) == 1
    assert tool_failures == []
    assert [event.outcome for event in run.of_type("tool-call-completed")] == [
        "failure",
        "success",
    ]
    [diagnostic] = run.of_type("diagnostic")
    assert (diagnostic.severity, diagnostic.category) == ("warning", "gateway")
    assert diagnostic.message == "the approval request for edit raised an error"


async def test_a_run_goes_on_after_its_broker_raised(
    scope: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        InteractionBroker, "request_approval", _OlderBroker.request_approval
    )

    write = ("write_file", {"path": "new.txt", "content": "x"})
    run = await _drive(_internal_tools(), scope, write, write)

    for call_id in ("c1", "c2"):
        _assert_refused(run.completed(call_id))
    assert run.events[-1].type == "run-terminated"
    assert run.events[-1].payload.reason == "natural-completion"
    assert not (scope / "new.txt").exists()


@pytest.mark.parametrize("diagnostic_raises_too", [False, True])
async def test_a_sink_that_raises_on_the_request_refuses_the_call(
    diagnostic_raises_too: bool,
) -> None:
    def fail(event: RuntimeEvent) -> None:
        raise RuntimeError("secret detail")

    run = _Recorder(on_request=fail)
    record = run._record

    async def sink(event: RuntimeEvent) -> None:
        await record(event)
        if diagnostic_raises_too and event.type == "diagnostic":
            raise RuntimeError("secret detail")

    run.emitter._sink = sink

    [result] = await run.call("edit")

    _assert_refused(result)
    assert run.ran == []
    [diagnostic] = run.of_type("diagnostic")
    assert "secret" not in diagnostic.message
    [request] = run.of_type("approval-requested")
    assert not run.broker.resolve_approval(
        request.request_id, decision="allow", scope="once"
    )


async def test_a_yes_does_not_survive_an_error_that_follows_it() -> None:
    run = _Recorder()
    record = run._record

    async def sink(event: RuntimeEvent) -> None:
        if event.type == "approval-requested":
            assert run.broker.resolve_approval(
                event.payload.request_id, decision="allow", scope="session"
            )
        else:
            await record(event)
        if event.type == "approval-resolved":
            raise RuntimeError("secret detail")

    run.emitter._sink = sink
    context = run.context()

    for _ in range(2):
        [result] = await run.call("edit", context=context)
        _assert_refused(result)

    # Nothing ran, and the yes for the whole session was not remembered.
    assert run.ran == []
    assert context.session_approval_memory == {}
    assert len(run.of_type("approval-resolved")) == 2


async def test_a_stop_while_an_approval_waits_denies_the_call() -> None:
    run = _Recorder(on_request=lambda event: run.broker.stop_run())

    with anyio.fail_after(5):
        [result] = await run.call("edit")

    assert result.error is not None
    assert result.error.category == ErrorCategory.POLICY_DENIAL
    assert result.error.reason == "reviewer disconnected"
    assert run.of_type("diagnostic") == []
    [request] = run.of_type("approval-requested")
    assert not run.broker.resolve_approval(
        request.request_id, decision="allow", scope="once"
    )


async def test_cancelling_the_task_while_an_approval_waits_leaves_nothing() -> None:
    results: list[object] = []

    with anyio.fail_after(5):
        async with anyio.create_task_group() as task_group:
            run = _Recorder(on_request=lambda event: task_group.cancel_scope.cancel())
            results.extend(await run.call("edit"))

    # The cancel passes through: it is not turned into a refusal.
    assert task_group.cancel_scope.cancelled_caught
    assert results == []
    assert [event.type for event in run.events] == [
        "tool-call-started",
        "approval-requested",
    ]
    [request] = run.of_type("approval-requested")
    assert not run.broker.resolve_approval(
        request.request_id, decision="allow", scope="once"
    )


@pytest.mark.parametrize("policy", sorted(_ASKING_POLICIES))
async def test_a_policy_that_asks_never_asks_by_itself(policy: str) -> None:
    """A question inside a policy can come before a later policy's deny (#44)."""
    run = _Recorder()
    asked: list[object] = []

    class CountingBroker:
        reviewer_attached = True

        async def request_approval(self, **request: object) -> ApprovalResolution:
            asked.append(request)
            return ApprovalResolution(
                decision="allow", scope="once", reason=None, source="reviewer"
            )

    context = RunContext(session_id="s", working_scope=Path("."))
    context.interactions = CountingBroker()  # type: ignore[assignment]

    verdict = await _ASKING_POLICIES[policy](
        ToolCallRequest(call_id="c1", tool_name="edit", input={}),
        ToolDescriptor(name="edit", description="d", input_schema={"type": "object"}),
        context,
        run.emitter,
    )

    assert isinstance(verdict, PolicyAsk)
    assert asked == []
