"""The desktop's reason fixture matches the runtime's own words (096 T012).

``apps/desktop/src/__tests__/fixtures/runtime-reasons.json`` holds one sample
per reason matcher of the desktop window's translation table. The window is
TypeScript and cannot import the runtime, so this file is the link: each sample
text must equal what the runtime produces for the sample's parts, so a reworded
runtime reason turns this test red instead of silently leaving the window with
an English sentence.

How each text is obtained from the runtime:

* constants: ``_OUTSIDE_SCOPE`` and ``_NOT_TEXT`` (tools.internal),
  ``WORKSPACE_NOT_BOUND_REASON`` (gateway.gateway) and ``_DEFAULT_DENIAL_REASON``
  (approval.approval) are read as they are;
* functions: the sentences built inline are produced by running the smallest
  public path that yields them with the sample's parts: ``InteractionBroker``,
  ``HumanApproval``, ``ToolGateway.execute_batch``, ``InternalToolAdapter.invoke``
  and ``rebuild_session``. No source text is matched.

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

from loopplane.approval import HumanApproval
from loopplane.approval.approval import _DEFAULT_DENIAL_REASON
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
from loopplane.gateway import WORKSPACE_NOT_BOUND_REASON, ToolGateway
from loopplane.gateway.spi import ErrorOutput
from loopplane.model import ToolCallRequest, ToolDescriptor
from loopplane.model.content import TextBlock, ToolCallBlock, ToolResultBlock
from loopplane.tools.internal import _NOT_TEXT, _OUTSIDE_SCOPE, InternalToolAdapter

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

SAMPLES: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))[
    "samples"
]

_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

Parts = dict[str, str]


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


async def _adapter_error(tool: str, call_input: dict[str, object], scope: Path) -> str:
    """The reason the file-tool adapter gives for a call that it refuses."""
    adapter = InternalToolAdapter()
    async for output in adapter.invoke(tool, call_input, _context(scope)):
        if isinstance(output, ErrorOutput):
            return output.message
    raise AssertionError(f"{tool} did not fail")


async def _stale_reason(tool: str, raw: str, scope: Path) -> str:
    """Read ``raw``, change it on disk, then try to write or edit it."""
    adapter = InternalToolAdapter()
    context = _context(scope)
    target = scope / raw
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("first", encoding="utf-8")
    async for _ in adapter.invoke("read_file", {"path": raw}, context):
        pass
    target.write_text("second", encoding="utf-8")
    call_input: dict[str, object] = (
        {"path": raw, "content": "x"}
        if tool == "write_file"
        else {"path": raw, "old_string": "second", "new_string": "third"}
    )
    async for output in adapter.invoke(tool, call_input, context):
        if isinstance(output, ErrorOutput):
            return output.message
    raise AssertionError(f"{tool} did not fail")


async def _gateway_reason(gateway: ToolGateway, tool: str, scope: Path) -> str:
    results = await gateway.execute_batch(
        [ToolCallRequest(call_id="c1", tool_name=tool, input={})],
        parallel=False,
        context=_context(scope),
        emitter=_emitter(),
    )
    error = results[0].error
    assert error is not None
    return error.reason


async def _disconnect_reason() -> str:
    sink = _Collector()
    broker = InteractionBroker(emitter=_emitter(sink))
    broker.attach_reviewer()
    reasons: list[str | None] = []

    async def ask() -> None:
        resolution = await broker.request_approval(
            call_id="c1", tool_name="write_file", input_summary="path='a'"
        )
        reasons.append(resolution.reason)

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            group.start_soon(ask)
            while not sink.events:  # the request is pending once its event is out
                await anyio.sleep(0.01)
            broker.on_disconnect()
    assert reasons and reasons[0] is not None
    return reasons[0]


async def _approval_reason(
    call: ToolCallRequest, approval: HumanApproval, scope: Path
) -> str:
    verdict = await approval(
        call, _descriptor(call.tool_name), _context(scope), _emitter()
    )
    reason = getattr(verdict, "reason", None)
    assert isinstance(reason, str)
    return reason


class _Forbidden:
    autonomous_invocation = "forbidden"
    approval_required = False


async def _no_user_reason(scope: Path) -> str:
    return await _adapter_error(
        "ask_user",
        {"questions": [{"text": "which?", "options": ["a", "b"]}]},
        scope,
    )


async def _unanswered_reason(scope: Path) -> str:
    # A broker with no reviewer attached answers None at once: unanswered.
    context = _context(scope)
    context.interactions = InteractionBroker(emitter=_emitter())
    adapter = InternalToolAdapter()
    async for output in adapter.invoke(
        "ask_user", {"questions": [{"text": "which?", "options": ["a", "b"]}]}, context
    ):
        if isinstance(output, ErrorOutput):
            return output.message
    raise AssertionError("ask_user did not fail")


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


async def _write_not_found(raw: str, scope: Path) -> str:
    # A write refuses with "no such file or directory" when the OS reports the
    # target (or a part of it) gone at the moment of writing.
    with mock.patch("pathlib.Path.write_bytes", side_effect=FileNotFoundError()):
        return await _adapter_error("write_file", {"path": raw, "content": "x"}, scope)


async def _timeout_reason(parts: Parts, scope: Path) -> str:
    async def slow(call_input: dict[str, object], context: RunContext) -> list[Any]:
        await anyio.sleep(30)
        return []

    gateway = ToolGateway(call_timeout_seconds=float(parts["seconds"]))
    gateway.register(_descriptor(parts["tool"]), slow)
    with anyio.fail_after(10):
        return await _gateway_reason(gateway, parts["tool"], scope)


async def _unbound_reason(scope: Path) -> str:
    # A file tool marked workspace-bound-only, on a run with no bound folder.
    gateway = ToolGateway()
    gateway.register_adapter(InternalToolAdapter(), workspace_bound_only=True)
    context = RunContext(
        session_id="session-1", working_scope=scope, workspace_bound=False
    )
    results = await gateway.execute_batch(
        [ToolCallRequest(call_id="c1", tool_name="read_file", input={"path": "a"})],
        parallel=False,
        context=context,
        emitter=_emitter(),
    )
    error = results[0].error
    assert error is not None
    assert error.reason == WORKSPACE_NOT_BOUND_REASON
    return error.reason


async def _const(text: str) -> str:
    return text


async def _outside(scope: Path) -> str:
    reason = await _adapter_error("read_file", {"path": "../escape.txt"}, scope)
    assert reason == _OUTSIDE_SCOPE
    return reason


async def _not_text(scope: Path) -> str:
    (scope / "blob.bin").write_bytes(b"\xff\xfe\x00\x80")
    reason = await _adapter_error("read_file", {"path": "blob.bin"}, scope)
    assert reason == _NOT_TEXT
    return reason


# One producer per sample id: the sample's parts drive the runtime, and what the
# runtime then writes is the text the fixture must hold.
PRODUCERS: dict[str, Callable[[Parts, Path], Awaitable[str]]] = {
    "outside-folder": lambda parts, scope: _outside(scope),
    "no-folder": lambda parts, scope: _unbound_reason(scope),
    "refused-by-person": lambda parts, scope: _const(_DEFAULT_DENIAL_REASON),
    "cancelled-waiting": lambda parts, scope: _disconnect_reason(),
    "tool-unavailable-autonomous": lambda parts, scope: _approval_reason(
        ToolCallRequest(call_id="c1", tool_name=parts["tool"], input={}),
        HumanApproval(skill_profiles={parts["tool"]: _Forbidden()}),
        scope,
    ),
    "tool-unavailable-unknown": lambda parts, scope: _gateway_reason(
        ToolGateway(), parts["name"], scope
    ),
    "file-not-found-read": lambda parts, scope: _adapter_error(
        "read_file", {"path": parts["path"]}, scope
    ),
    "file-not-found-write": lambda parts, scope: _write_not_found(parts["path"], scope),
    "file-not-found-edit": lambda parts, scope: _adapter_error(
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
    "no-person-questions": lambda parts, scope: _no_user_reason(scope),
    "no-person-reviewer": lambda parts, scope: _approval_reason(
        ToolCallRequest(call_id="c1", tool_name="write_file", input={}),
        HumanApproval(),
        scope,
    ),
    "question-unanswered": lambda parts, scope: _unanswered_reason(scope),
}


def test_the_fixture_has_a_producer_for_every_sample_and_no_sample_is_unproduced() -> (
    None
):
    ids = [sample["id"] for sample in SAMPLES]
    assert len(ids) == len(set(ids)), "a sample id appears twice"
    assert set(ids) == set(PRODUCERS)


def test_every_reason_of_fr005_has_a_sample() -> None:
    assert {sample["kind"] for sample in SAMPLES} >= FR005_KINDS
    assert {sample["kind"] for sample in SAMPLES} <= FR005_KINDS


@pytest.mark.parametrize("sample", SAMPLES, ids=[sample["id"] for sample in SAMPLES])
async def test_the_sample_text_is_what_the_runtime_writes(
    sample: dict[str, Any], tmp_path: Path
) -> None:
    produced = await PRODUCERS[sample["id"]](sample["parts"], tmp_path)

    assert produced == sample["text"]
    # The parts the sample says it carries are in the text, and only they vary.
    for value in sample["parts"].values():
        assert value in sample["text"]
