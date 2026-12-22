"""ADR 0024: the approval comes last, on the input that will run (#44, #45).

The first half drives a real :class:`LoopPlaneHost`, so the policies are the ones
the host composes. The second half drives a ``ToolGateway`` with a hook, because
the host configuration takes no hook registry.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from loopplane.approval import HumanApproval, InteractionBroker, PolicyDecider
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
    TextIncrement,
    ToolCallRequest,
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
