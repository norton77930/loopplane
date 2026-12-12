"""The desktop's reason fixture matches the runtime's own words (096 T012).

``apps/desktop/src/__tests__/fixtures/runtime-reasons.json`` holds one sample
per reason matcher of the desktop window's translation table. The window is
TypeScript and cannot import the runtime, so this file is the link: each sample
text must equal what the window receives for the step, so a reworded runtime
reason turns this test red instead of silently leaving the window with an
English sentence.

What the window receives for a refused, failed or unavailable call is the
reason of the gateway's result for it (``ToolGateway.execute_batch``): the
gateway adds nothing to a policy's or a tool's sentence, but a policy or tool
may word a sentence differently from the constant next to it (the workspace
rules write ``'write_file' denied by reviewer`` where the approval boundary
writes ``denied by reviewer``). So every sample is produced by running the call
through the gateway, with the decider the desktop or the approval boundary
supplies, and reading the result's reason. No constant below the gateway is
read and no source text is matched.

The one exception is ``repaired``: that sentence is written when a stored
session is read back, so it comes from ``rebuild_session``, the path that
gives a reopened conversation its tool results.

The test reads the fixture as a file and imports the runtime only.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

import anyio
import pytest

from loopplane.approval import HumanApproval, PermissionRule, PolicyDecider
from loopplane.approval.interactions import InteractionBroker
from loopplane.checkpoint import (
    AssistantMessageRecord,
    SessionMetaRecord,
    UserInputRecord,
    rebuild_session,
)
from loopplane.context import RunContext
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.events.envelope import ApprovalRequestedEvent
from loopplane.gateway import ToolGateway
from loopplane.governance import (
    PermissionRuleSet,
    PermissionRuleSpec,
    capability_policy,
    network_policy,
    rule_dsl_policy,
)
from loopplane.model import ToolCallRequest, ToolDescriptor
from loopplane.model.content import TextBlock, ToolCallBlock, ToolResultBlock
from loopplane.tools.internal import InternalToolAdapter

pytestmark = pytest.mark.anyio

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "apps"
    / "desktop"
    / "src"
    / "__tests__"
    / "fixtures"
    / "runtime-reasons.json"
)

# The twelve reasons of spec 096 FR-005; every one needs at least one sample.
FR005_KINDS = {
    "outside-folder",
    "no-folder",
    "refused-by-person",
    "cancelled-waiting",
    "tool-unavailable",
    "file-not-found",
    "not-text",
    "changed-since-read",
    "time-limit",
    "repaired",
    "no-person",
    "question-unanswered",
}
# Reasons the window knows beyond FR-005's minimum ("at least"): a tool the
# run's cancel stopped reads Cancelled (096 FR-002; #68).
# The reasons of a refusal that no person made (the rules, the session's memory,
# a policy or a failed approval handler; #23) are known beyond that minimum too.
LATER_KINDS = {
    "cancelled-running",
    "denied-earlier",
    "denied-by-rule",
    "approval-failed",
    "capability-policy",
    "network-disabled",
}

SAMPLES: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))[
    "samples"
]

_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

Parts = dict[str, str]

# The workspace rules of the desktop (095): a write asks the person on every call.
_ASK_BEFORE_WRITE = rule_dsl_policy(
    PermissionRuleSet(
        rules=(PermissionRuleSpec(tool="write_file", decision="ask"),),
        default="allow",
    )
)


class _Collector:
    def __init__(self) -> None:
        self.events: list[RuntimeEvent] = []

    async def __call__(self, event: RuntimeEvent) -> None:
        self.events.append(event)


def _emitter(sink: _Collector | None = None) -> EventEmitter:
    return EventEmitter(
        session_id="session-1",
        sequencer=EventSequencer(),
        sink=sink or _Collector(),
    )


def _context(scope: Path) -> RunContext:
    return RunContext(session_id="session-1", working_scope=scope)


def _descriptor(name: str) -> ToolDescriptor:
    return ToolDescriptor(
        name=name,
        description="a tool",
        input_schema={"type": "object", "properties": {}},
    )


async def _never_runs(call_input: dict[str, object], context: RunContext) -> list[Any]:
    raise AssertionError("a refused call must not reach the tool")


async def _result_reason(
    gateway: ToolGateway,
    tool: str,
    call_input: dict[str, object],
    context: RunContext,
    emitter: EventEmitter | None = None,
) -> str:
    """The reason of the gateway's result for one call: what the window receives."""
    results = await gateway.execute_batch(
        [ToolCallRequest(call_id="c1", tool_name=tool, input=call_input)],
        parallel=False,
        context=context,
        emitter=emitter or _emitter(),
    )
    error = results[0].error
    assert error is not None, f"{tool} did not fail"
    return error.reason


def _file_tools() -> ToolGateway:
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter())
    return gateway


async def _file_tool_reason(
    tool: str, call_input: dict[str, object], scope: Path
) -> str:
    """The reason of the gateway's result for a file-tool call that fails."""
    return await _result_reason(_file_tools(), tool, call_input, _context(scope))


async def _stale_reason(tool: str, raw: str, scope: Path) -> str:
    """Read ``raw``, change it on disk, then try to write or edit it."""
    gateway = _file_tools()
    context = _context(scope)
    target = scope / raw
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("first", encoding="utf-8")
    await gateway.execute_batch(
        [ToolCallRequest(call_id="c0", tool_name="read_file", input={"path": raw})],
        parallel=False,
        context=context,
        emitter=_emitter(),
    )
    target.write_text("second", encoding="utf-8")
    call_input: dict[str, object] = (
        {"path": raw, "content": "x"}
        if tool == "write_file"
        else {"path": raw, "old_string": "second", "new_string": "third"}
    )
    return await _result_reason(gateway, tool, call_input, context)


async def _write_not_found(raw: str, scope: Path) -> str:
    # A write refuses with "no such file or directory" when the OS reports the
    # target (or a part of it) gone at the moment of writing.
    with mock.patch("pathlib.Path.write_bytes", side_effect=FileNotFoundError()):
        return await _file_tool_reason(
            "write_file", {"path": raw, "content": "x"}, scope
        )


async def _decided_reason(
    decider: PolicyDecider,
    scope: Path,
    *,
    tool: str = "write_file",
    reviewer: Callable[[InteractionBroker, str], None] | None = None,
) -> str:
    """The reason of the gateway's result for a call the ``decider`` refuses.

    With a ``reviewer``, the run has an attached reviewer and the call waits for
    its answer: ``reviewer(broker, request_id)`` gives it once the approval is
    requested. Without one, the run has no reviewer.
    """
    sink = _Collector()
    emitter = _emitter(sink)
    context = _context(scope)
    broker: InteractionBroker | None = None
    if reviewer is not None:
        broker = InteractionBroker(emitter=emitter)
        broker.attach_reviewer()
        context.interactions = broker
    gateway = ToolGateway(decide=decider)
    gateway.register(_descriptor(tool), _never_runs)
    reasons: list[str] = []

    async def call() -> None:
        reasons.append(await _result_reason(gateway, tool, {}, context, emitter))

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            group.start_soon(call)
            if reviewer is not None:
                assert broker is not None
                reviewer(broker, await _approval_request_id(sink))
    return reasons[0]


async def _denied_earlier_reason(scope: Path) -> str:
    # The person chose "deny for this session" for the tool before.
    sink = _Collector()
    context = _context(scope)
    context.session_approval_memory["write_file"] = "deny"
    gateway = ToolGateway(decide=HumanApproval())
    gateway.register(_descriptor("write_file"), _never_runs)
    return await _result_reason(gateway, "write_file", {}, context, _emitter(sink))


def _handler_raises(broker: InteractionBroker, request_id: str) -> None:
    # What the host's approval relay answers when the handler of the window fails
    # (`loopplane.host.host`): a denial that carries its own reason.
    assert broker.resolve_approval(
        request_id, decision="deny", scope="once", reason="approval handler raised"
    )


async def _policy_reason(decider: PolicyDecider, tool: str, scope: Path, **flags: bool) -> str:
    """The reason of the gateway's result for a call a decide-stage policy refuses."""
    gateway = ToolGateway(decide=decider)
    gateway.register(
        ToolDescriptor(
            name=tool,
            description="a tool",
            input_schema={"type": "object", "properties": {}},
            **flags,
        ),
        _never_runs,
    )
    return await _result_reason(gateway, tool, {}, _context(scope))


async def _approval_request_id(sink: _Collector) -> str:
    while True:  # the request is pending once its event is out
        for event in sink.events:
            if isinstance(event, ApprovalRequestedEvent):
                return event.payload.request_id
        await anyio.sleep(0.01)


def _person_refuses(broker: InteractionBroker, request_id: str) -> None:
    # The window's Deny sends no reason of its own.
    assert broker.resolve_approval(request_id, decision="deny", scope="once")


def _person_leaves(broker: InteractionBroker, request_id: str) -> None:
    broker.on_disconnect()


class _Forbidden:
    autonomous_invocation = "forbidden"
    approval_required = False


async def _unanswered_reason(scope: Path) -> str:
    # A broker with no reviewer attached answers None at once: unanswered.
    context = _context(scope)
    context.interactions = InteractionBroker(emitter=_emitter())
    return await _result_reason(
        _file_tools(),
        "ask_user",
        {"questions": [{"text": "which?", "options": ["a", "b"]}]},
        context,
    )


async def _repaired_reason() -> str:
    records: list[Any] = [
        SessionMetaRecord(
            session_id="s1",
            sequence=1,
            recorded_at=_NOW,
            payload={"created_at": _NOW, "label": "test session"},
        ),
        UserInputRecord(
            session_id="s1",
            sequence=2,
            recorded_at=_NOW,
            payload={"blocks": [TextBlock(text="go")]},
        ),
        AssistantMessageRecord(
            session_id="s1",
            sequence=3,
            recorded_at=_NOW,
            payload={
                "blocks": [ToolCallBlock(call_id="c-lost", tool_name="echo", input={})]
            },
        ),
    ]
    rebuilt = rebuild_session(records)  # the process died between call and result
    blocks = [b for e in rebuilt.entries for b in e.blocks]
    results = [b for b in blocks if isinstance(b, ToolResultBlock)]
    assert len(results) == 1 and results[0].error is not None
    return results[0].error.reason


async def _timeout_reason(parts: Parts, scope: Path) -> str:
    async def slow(call_input: dict[str, object], context: RunContext) -> list[Any]:
        await anyio.sleep(30)
        return []

    gateway = ToolGateway(call_timeout_seconds=float(parts["seconds"]))
    gateway.register(_descriptor(parts["tool"]), slow)
    with anyio.fail_after(10):
        return await _result_reason(gateway, parts["tool"], {}, _context(scope))


async def _stopped_reason(scope: Path) -> str:
    # The run is cancelled while the tool is still running (#68).
    async def stopped_mid_run(
        call_input: dict[str, object], context: RunContext
    ) -> list[Any]:
        context.cancellation.set()
        await anyio.sleep(30)
        return []

    gateway = ToolGateway()
    gateway.register(_descriptor("slow_tool"), stopped_mid_run)
    with anyio.fail_after(10):
        return await _result_reason(gateway, "slow_tool", {}, _context(scope))


async def _unbound_reason(scope: Path) -> str:
    # A file tool marked workspace-bound-only, on a run with no bound folder.
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter(), workspace_bound_only=True)
    context = RunContext(
        session_id="session-1", working_scope=scope, workspace_bound=False
    )
    return await _result_reason(gateway, "read_file", {"path": "a"}, context)


async def _outside(scope: Path) -> str:
    return await _file_tool_reason("read_file", {"path": "../escape.txt"}, scope)


async def _not_text(scope: Path) -> str:
    (scope / "blob.bin").write_bytes(b"\xff\xfe\x00\x80")
    return await _file_tool_reason("read_file", {"path": "blob.bin"}, scope)


# One producer per sample id: the sample's parts drive the runtime, and what the
# gateway's result then says is the text the fixture must hold.
PRODUCERS: dict[str, Callable[[Parts, Path], Awaitable[str]]] = {
    "outside-folder": lambda parts, scope: _outside(scope),
    "no-folder": lambda parts, scope: _unbound_reason(scope),
    # The approval boundary words a refusal bare; the workspace rules of the
    # desktop quote the tool name (`'write_file' denied by reviewer`).
    "refused-by-person": lambda parts, scope: _decided_reason(
        HumanApproval(), scope, reviewer=_person_refuses
    ),
    "refused-by-person-named": lambda parts, scope: _decided_reason(
        _ASK_BEFORE_WRITE, scope, reviewer=_person_refuses
    ),
    "cancelled-waiting": lambda parts, scope: _decided_reason(
        HumanApproval(), scope, reviewer=_person_leaves
    ),
    "cancelled-running": lambda parts, scope: _stopped_reason(scope),
    "tool-unavailable-autonomous": lambda parts, scope: _decided_reason(
        HumanApproval(skill_profiles={parts["tool"]: _Forbidden()}),
        scope,
        tool=parts["tool"],
    ),
    "tool-unavailable-unknown": lambda parts, scope: _result_reason(
        ToolGateway(), parts["name"], {}, _context(scope)
    ),
    "file-not-found-read": lambda parts, scope: _file_tool_reason(
        "read_file", {"path": parts["path"]}, scope
    ),
    "file-not-found-write": lambda parts, scope: _write_not_found(parts["path"], scope),
    "file-not-found-edit": lambda parts, scope: _file_tool_reason(
        "edit_file",
        {"path": parts["path"], "old_string": "a", "new_string": "b"},
        scope,
    ),
    "not-text": lambda parts, scope: _not_text(scope),
    "changed-since-read-write": lambda parts, scope: _stale_reason(
        "write_file", parts["path"], scope
    ),
    "changed-since-read-edit": lambda parts, scope: _stale_reason(
        "edit_file", parts["path"], scope
    ),
    "time-limit": _timeout_reason,
    "repaired": lambda parts, scope: _repaired_reason(),
    "no-person-questions": lambda parts, scope: _file_tool_reason(
        "ask_user",
        {"questions": [{"text": "which?", "options": ["a", "b"]}]},
        scope,
    ),
    "no-person-reviewer": lambda parts, scope: _decided_reason(HumanApproval(), scope),
    "no-person-reviewer-named": lambda parts, scope: _decided_reason(
        _ASK_BEFORE_WRITE, scope
    ),
    "question-unanswered": lambda parts, scope: _unanswered_reason(scope),
}


# One sample per matcher and the runtime's own sentence for it (#23).
PRODUCERS.update(
    {
        "denied-earlier": lambda parts, scope: _denied_earlier_reason(scope),
        "denied-by-permission-rule": lambda parts, scope: _decided_reason(
            HumanApproval(
                rules=[
                    PermissionRule(
                        matcher=parts["tool"], effect="deny", scope="project"
                    )
                ]
            ),
            scope,
            tool=parts["tool"],
        ),
        "denied-by-rule-named": lambda parts, scope: _decided_reason(
            rule_dsl_policy(
                PermissionRuleSet(
                    rules=(
                        PermissionRuleSpec(tool=parts["tool"], decision="deny"),
                    ),
                    default="allow",
                )
            ),
            scope,
            tool=parts["tool"],
        ),
        "approval-handler-raised": lambda parts, scope: _decided_reason(
            HumanApproval(), scope, reviewer=_handler_raises
        ),
        "capability-not-read-only": lambda parts, scope: _policy_reason(
            capability_policy(require_read_only=True), parts["tool"], scope
        ),
        "capability-not-concurrency-safe": lambda parts, scope: _policy_reason(
            capability_policy(require_concurrency_safe=True),
            parts["tool"],
            scope,
            read_only=True,
        ),
        "network-disabled": lambda parts, scope: _policy_reason(
            network_policy(allow_network=False),
            parts["tool"],
            scope,
            network=True,
        ),
    }
)


def test_the_fixture_has_a_producer_for_every_sample_and_no_sample_is_unproduced() -> (
    None
):
    ids = [sample["id"] for sample in SAMPLES]
    assert len(ids) == len(set(ids)), "a sample id appears twice"
    assert set(ids) == set(PRODUCERS)


def test_every_reason_of_fr005_has_a_sample() -> None:
    assert {sample["kind"] for sample in SAMPLES} >= FR005_KINDS
    assert {sample["kind"] for sample in SAMPLES} <= FR005_KINDS | LATER_KINDS


@pytest.mark.parametrize("sample", SAMPLES, ids=[sample["id"] for sample in SAMPLES])
async def test_the_sample_text_is_what_the_runtime_writes(
    sample: dict[str, Any], tmp_path: Path
) -> None:
    produced = await PRODUCERS[sample["id"]](sample["parts"], tmp_path)

    assert produced == sample["text"]
    # The parts the sample says it carries are in the text, and only they vary.
    for value in sample["parts"].values():
        assert value in sample["text"]


async def test_a_reviewer_who_leaves_reads_the_same_on_both_approval_paths(
    tmp_path: Path,
) -> None:
    # The disconnect sentence is the broker's own, so it carries no tool name on
    # either path; one sample stands for both.
    for decider in (HumanApproval(), _ASK_BEFORE_WRITE):
        reason = await _decided_reason(decider, tmp_path, reviewer=_person_leaves)

        assert reason == "reviewer disconnected"
