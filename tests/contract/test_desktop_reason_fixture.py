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

``runtime-denials.json`` beside it holds the sentences that only a collapsed row
reads (ADR 0035). A sample's ``cause`` is what the shared package reads from its
category and text; the CLI has to read the same from them, so its table and the
TypeScript one cannot drift apart.

The test reads the fixtures as files and imports the runtime only.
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

from loopplane.approval import (
    HumanApproval,
    PermissionRule,
    PolicyAsk,
    PolicyDecider,
)
from loopplane.approval.escalation import REVIEW_REFUSALS
from loopplane.approval.interactions import InteractionBroker
from loopplane.checkpoint import (
    AssistantMessageRecord,
    SessionMetaRecord,
    UserInputRecord,
    rebuild_session,
)
from loopplane.cli.tool_outcome import outcome_note
from loopplane.context import (
    ApprovalReview,
    ApprovalReviewReason,
    ApprovalReviewRequest,
    PlanModeState,
    RunContext,
    SubagentFanout,
)
from loopplane.errors import NormalizedError
from loopplane.events import EventSequencer, RuntimeEvent
from loopplane.events.emitter import EventEmitter
from loopplane.events.envelope import ApprovalRequestedEvent, ToolCallCompletedPayload
from loopplane.gateway import ToolGateway
from loopplane.governance import (
    PermissionRuleSet,
    PermissionRuleSpec,
    capability_policy,
    network_policy,
    plan_mode_policy,
    rule_dsl_policy,
)
from loopplane.model import ToolCallRequest, ToolDescriptor
from loopplane.model.content import TextBlock, ToolCallBlock, ToolResultBlock
from loopplane.tools.background import BackgroundTasksAdapter, BackgroundTaskSupervisor
from loopplane.tools.internal import InternalToolAdapter
from loopplane.tools.messaging import SwarmSupervisor, SwarmToolsAdapter
from loopplane.tools.scheduling import ScheduleSupervisor, SchedulingToolsAdapter
from loopplane.tools.subagent import SpawnSubagentAdapter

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

DENIALS: list[dict[str, Any]] = json.loads(
    FIXTURE.with_name("runtime-denials.json").read_text(encoding="utf-8")
)["samples"]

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


async def _result_error(
    gateway: ToolGateway,
    tool: str,
    call_input: dict[str, object],
    context: RunContext,
    emitter: EventEmitter | None = None,
) -> NormalizedError:
    """The error of the gateway's result for one call: what the window receives."""
    results = await gateway.execute_batch(
        [ToolCallRequest(call_id="c1", tool_name=tool, input=call_input)],
        parallel=False,
        context=context,
        emitter=emitter or _emitter(),
    )
    error = results[0].error
    assert error is not None, f"{tool} did not fail"
    return error


def _file_tools() -> ToolGateway:
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter())
    return gateway


async def _file_tool_error(
    tool: str, call_input: dict[str, object], scope: Path
) -> NormalizedError:
    """The error of the gateway's result for a file-tool call that fails."""
    return await _result_error(_file_tools(), tool, call_input, _context(scope))


async def _stale_error(tool: str, raw: str, scope: Path) -> NormalizedError:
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
    return await _result_error(gateway, tool, call_input, context)


async def _write_not_found(raw: str, scope: Path) -> NormalizedError:
    # A write refuses with "no such file or directory" when the OS reports the
    # target (or a part of it) gone at the moment of writing.
    with mock.patch("pathlib.Path.write_bytes", side_effect=FileNotFoundError()):
        return await _file_tool_error(
            "write_file", {"path": raw, "content": "x"}, scope
        )


async def _decided_error(
    decider: PolicyDecider,
    scope: Path,
    *,
    tool: str = "write_file",
    reviewer: Callable[[InteractionBroker, str], None] | None = None,
) -> NormalizedError:
    """The error of the gateway's result for a call the ``decider`` refuses.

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
    errors: list[NormalizedError] = []

    async def call() -> None:
        errors.append(await _result_error(gateway, tool, {}, context, emitter))

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            group.start_soon(call)
            if reviewer is not None:
                assert broker is not None
                reviewer(broker, await _approval_request_id(sink))
    return errors[0]


async def _denied_earlier_error(scope: Path) -> NormalizedError:
    # The person chose "deny for this session" for the tool before.
    sink = _Collector()
    context = _context(scope)
    context.session_approval_memory["write_file"] = "deny"
    gateway = ToolGateway(decide=HumanApproval())
    gateway.register(_descriptor("write_file"), _never_runs)
    return await _result_error(gateway, "write_file", {}, context, _emitter(sink))


def _handler_raises(broker: InteractionBroker, request_id: str) -> None:
    # What the host's approval relay answers when the handler of the window fails
    # (`loopplane.host.host`): a denial that carries its own reason.
    assert broker.resolve_approval(
        request_id, decision="deny", scope="once", reason="approval handler raised"
    )


async def _policy_error(
    decider: PolicyDecider, tool: str, scope: Path, **flags: bool
) -> NormalizedError:
    """The error of the gateway's result for a call a decide-stage policy refuses."""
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
    return await _result_error(gateway, tool, {}, _context(scope))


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


async def _unanswered_error(scope: Path) -> NormalizedError:
    # A broker with no reviewer attached answers None at once: unanswered.
    context = _context(scope)
    context.interactions = InteractionBroker(emitter=_emitter())
    return await _result_error(
        _file_tools(),
        "ask_user",
        {"questions": [{"text": "which?", "options": ["a", "b"]}]},
        context,
    )


async def _repaired_error() -> NormalizedError:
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
    return results[0].error


async def _timeout_error(parts: Parts, scope: Path) -> NormalizedError:
    async def slow(call_input: dict[str, object], context: RunContext) -> list[Any]:
        await anyio.sleep(30)
        return []

    gateway = ToolGateway(call_timeout_seconds=float(parts["seconds"]))
    gateway.register(_descriptor(parts["tool"]), slow)
    with anyio.fail_after(10):
        return await _result_error(gateway, parts["tool"], {}, _context(scope))


async def _stopped_error(scope: Path) -> NormalizedError:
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
        return await _result_error(gateway, "slow_tool", {}, _context(scope))


class _Judge:
    """An approval model that settles nothing, for the reason it is given."""

    def __init__(self, reason: ApprovalReviewReason) -> None:
        self._reason = reason

    async def review(self, request: ApprovalReviewRequest) -> ApprovalReview:
        return ApprovalReview("ask", self._reason)


async def _ask_the_model(*_: object) -> PolicyAsk:
    return PolicyAsk(reason="no reviewer available", model_may_answer=True)


async def _review_error(reason: ApprovalReviewReason, scope: Path) -> NormalizedError:
    """A call the approval model did not allow, with nobody there to ask."""
    gateway = ToolGateway(decide=_ask_the_model)
    gateway.register(_descriptor("write_file"), _never_runs)
    context = _context(scope)
    context.approval_judge = _Judge(reason)
    return await _result_error(gateway, "write_file", {}, context)


async def _cap_error(tool: str, scope: Path, *, depth: int = 0) -> NormalizedError:
    """A call refused by a cap: at ``depth`` 1 by the depth cap, else by the count."""

    async def no_child(*_: Any, **__: Any) -> Any:
        raise AssertionError("a refused call must not start a child")

    def no_host(*_: Any) -> Any:
        raise AssertionError("a refused call must not build a child")

    gateway = ToolGateway()
    for adapter in (
        SpawnSubagentAdapter(build_child_host=no_host, max_subagent_depth=1),
        BackgroundTasksAdapter(max_subagent_depth=1),
        SchedulingToolsAdapter(max_subagent_depth=1),
        SwarmToolsAdapter(max_subagent_depth=1),
    ):
        gateway.register_adapter(adapter)
    call_input: dict[str, object] = {"instruction": "go"}
    if tool == "spawn_subagent":
        call_input = {"task": "go"}
    elif tool == "schedule_create":
        call_input["delay_seconds"] = 1
    elif tool == "message_send":
        call_input = {"to": "coordinator", "content": "hi"}
    async with anyio.create_task_group() as group:
        context = RunContext(
            session_id="session-1",
            working_scope=scope,
            subagent_depth=depth,
            subagent_fanout=SubagentFanout(0),
            background_tasks=BackgroundTaskSupervisor(
                task_group=group, run_child=no_child, max_tasks=0
            ),
            schedules=ScheduleSupervisor(
                task_group=group, run_child=no_child, max_schedules=0
            ),
            swarm=SwarmSupervisor(
                task_group=group, run_member=no_child, max_members=0, max_messages=0
            ),
        )
        return await _result_error(gateway, tool, call_input, context)


async def _incomplete_error(scope: Path) -> NormalizedError:
    results = await _file_tools().execute_batch(
        [
            ToolCallRequest(
                call_id="c1", tool_name="write_file", input={}, input_incomplete=True
            )
        ],
        parallel=False,
        context=_context(scope),
        emitter=_emitter(),
    )
    error = results[0].error
    assert error is not None
    return error


async def _unbound_error(scope: Path) -> NormalizedError:
    # A file tool marked workspace-bound-only, on a run with no bound folder.
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter(), workspace_bound_only=True)
    context = RunContext(
        session_id="session-1", working_scope=scope, workspace_bound=False
    )
    return await _result_error(gateway, "read_file", {"path": "a"}, context)


async def _outside(scope: Path) -> NormalizedError:
    return await _file_tool_error("read_file", {"path": "../escape.txt"}, scope)


async def _not_text(scope: Path) -> NormalizedError:
    (scope / "blob.bin").write_bytes(b"\xff\xfe\x00\x80")
    return await _file_tool_error("read_file", {"path": "blob.bin"}, scope)


# One producer per sample id: the sample's parts drive the runtime, and what the
# gateway's result then says is the text the fixture must hold.
PRODUCERS: dict[str, Callable[[Parts, Path], Awaitable[NormalizedError]]] = {
    "outside-folder": lambda parts, scope: _outside(scope),
    "no-folder": lambda parts, scope: _unbound_error(scope),
    # The approval boundary words a refusal bare; the workspace rules of the
    # desktop quote the tool name (`'write_file' denied by reviewer`).
    "refused-by-person": lambda parts, scope: _decided_error(
        HumanApproval(), scope, reviewer=_person_refuses
    ),
    "refused-by-person-named": lambda parts, scope: _decided_error(
        _ASK_BEFORE_WRITE, scope, reviewer=_person_refuses
    ),
    "cancelled-waiting": lambda parts, scope: _decided_error(
        HumanApproval(), scope, reviewer=_person_leaves
    ),
    "cancelled-running": lambda parts, scope: _stopped_error(scope),
    "tool-unavailable-autonomous": lambda parts, scope: _decided_error(
        HumanApproval(skill_profiles={parts["tool"]: _Forbidden()}),
        scope,
        tool=parts["tool"],
    ),
    "tool-unavailable-unknown": lambda parts, scope: _result_error(
        ToolGateway(), parts["name"], {}, _context(scope)
    ),
    "file-not-found-read": lambda parts, scope: _file_tool_error(
        "read_file", {"path": parts["path"]}, scope
    ),
    "file-not-found-write": lambda parts, scope: _write_not_found(parts["path"], scope),
    "file-not-found-edit": lambda parts, scope: _file_tool_error(
        "edit_file",
        {"path": parts["path"], "old_string": "a", "new_string": "b"},
        scope,
    ),
    "not-text": lambda parts, scope: _not_text(scope),
    "changed-since-read-write": lambda parts, scope: _stale_error(
        "write_file", parts["path"], scope
    ),
    "changed-since-read-edit": lambda parts, scope: _stale_error(
        "edit_file", parts["path"], scope
    ),
    "time-limit": _timeout_error,
    "repaired": lambda parts, scope: _repaired_error(),
    "no-person-questions": lambda parts, scope: _file_tool_error(
        "ask_user",
        {"questions": [{"text": "which?", "options": ["a", "b"]}]},
        scope,
    ),
    "no-person-reviewer": lambda parts, scope: _decided_error(HumanApproval(), scope),
    "no-person-reviewer-named": lambda parts, scope: _decided_error(
        _ASK_BEFORE_WRITE, scope
    ),
    "question-unanswered": lambda parts, scope: _unanswered_error(scope),
}


# One sample per matcher and the runtime's own sentence for it (#23).
PRODUCERS.update(
    {
        "denied-earlier": lambda parts, scope: _denied_earlier_error(scope),
        "denied-by-permission-rule": lambda parts, scope: _decided_error(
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
        "denied-by-rule-named": lambda parts, scope: _decided_error(
            rule_dsl_policy(
                PermissionRuleSet(
                    rules=(PermissionRuleSpec(tool=parts["tool"], decision="deny"),),
                    default="allow",
                )
            ),
            scope,
            tool=parts["tool"],
        ),
        "approval-handler-raised": lambda parts, scope: _decided_error(
            HumanApproval(), scope, reviewer=_handler_raises
        ),
        "capability-not-read-only": lambda parts, scope: _policy_error(
            capability_policy(require_read_only=True), parts["tool"], scope
        ),
        "capability-not-concurrency-safe": lambda parts, scope: _policy_error(
            capability_policy(require_concurrency_safe=True),
            parts["tool"],
            scope,
            read_only=True,
        ),
        "network-disabled": lambda parts, scope: _policy_error(
            network_policy(allow_network=False),
            parts["tool"],
            scope,
            network=True,
        ),
    }
)


def _review(
    reason: ApprovalReviewReason,
) -> Callable[[Path], Awaitable[NormalizedError]]:
    return lambda scope: _review_error(reason, scope)


# The sentences that only the collapsed row and the CLI read (ADR 0035).
DENIAL_PRODUCERS: dict[str, Callable[[Path], Awaitable[NormalizedError]]] = {
    "plan-mode": lambda scope: _policy_error(
        plan_mode_policy(PlanModeState(active=True)), "write_file", scope
    ),
    "subagent-depth": lambda scope: _cap_error("spawn_subagent", scope, depth=1),
    "subagent-fan-out": lambda scope: _cap_error("spawn_subagent", scope),
    "background-depth": lambda scope: _cap_error("task_create", scope, depth=1),
    "background-count": lambda scope: _cap_error("task_create", scope),
    "schedule-depth": lambda scope: _cap_error("schedule_create", scope, depth=1),
    "schedule-count": lambda scope: _cap_error("schedule_create", scope),
    "swarm-depth": lambda scope: _cap_error("swarm_dispatch", scope, depth=1),
    "swarm-member": lambda scope: _cap_error("swarm_dispatch", scope),
    "message-count": lambda scope: _cap_error("message_send", scope),
    **{f"review-{reason}": _review(reason) for reason in REVIEW_REFUSALS},
    "arguments-incomplete": _incomplete_error,
    "exit-code": lambda scope: _file_tool_error(
        "run_command", {"command": "exit 3"}, scope
    ),
}

# What the CLI says for each cause of the shared package, without the answer event.
# A cause that is missing here fails the test below, so neither table grows alone.
CLI_NOTES = {
    "rule": "a permission rule did not allow it",
    "planMode": "plan mode allows only tools that read",
    "network": "network access is turned off",
    "limit": "the limit set for this tool was reached",
    "noFolder": "it needs a folder bound to the conversation",
    "autonomous": "it is not for the agent to use on its own",
    "nobody": "it needs permission, and nobody was there to give it",
    "earlier": "permission was refused earlier in this session",
    "notAllowed": "it was not allowed",
    "outside": "the path is outside the working folder",
    "fileNotFound": "the tool reported an error",
    "fileChanged": "the file was not read first, or changed since",
    "incomplete": "the model's request was cut off",
    "unknownTool": "there is no such tool",
    "timeout": "it took too long and was stopped",
}


def _answered(sample: dict[str, Any]) -> bool:
    """Whether the CLI words the call from ``approval-resolved``, not its sentence."""
    return sample["cause"] in ("reviewer", "unanswered") or (
        sample["text"] in REVIEW_REFUSALS.values()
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

    assert produced.reason == sample["text"]
    if "cause" in sample:
        assert produced.category == sample["category"]
    # The parts the sample says it carries are in the text, and only they vary.
    for value in sample["parts"].values():
        assert value in sample["text"]


async def test_a_reviewer_who_leaves_reads_the_same_on_both_approval_paths(
    tmp_path: Path,
) -> None:
    # The disconnect sentence is the broker's own, so it carries no tool name on
    # either path; one sample stands for both.
    for decider in (HumanApproval(), _ASK_BEFORE_WRITE):
        error = await _decided_error(decider, tmp_path, reviewer=_person_leaves)

        assert error.reason == "reviewer disconnected"


def test_every_denial_sample_has_a_producer() -> None:
    assert [sample["id"] for sample in DENIALS] == list(DENIAL_PRODUCERS)


@pytest.mark.parametrize("sample", DENIALS, ids=[sample["id"] for sample in DENIALS])
async def test_the_denial_text_is_what_the_runtime_writes(
    sample: dict[str, Any], tmp_path: Path
) -> None:
    produced = await DENIAL_PRODUCERS[sample["id"]](tmp_path)

    assert (produced.reason, produced.category) == (sample["text"], sample["category"])


@pytest.mark.parametrize(
    "sample",
    [s for s in SAMPLES + DENIALS if "cause" in s and not _answered(s)],
    ids=lambda sample: sample["id"],
)
def test_the_cli_reads_the_same_cause_from_the_sample(sample: dict[str, Any]) -> None:
    payload = ToolCallCompletedPayload(
        call_id="c1",
        outcome="failure",
        error=NormalizedError(category=sample["category"], reason=sample["text"]),
        duration_seconds=0.1,
    )
    cause = sample["cause"]
    expected = (
        f"exit code {cause['exitCode']}"
        if isinstance(cause, dict)
        else CLI_NOTES[cause]
    )
    tool = sample.get("tool", "write_file")

    assert outcome_note(payload, tool_name=tool, refusal=None) == expected
