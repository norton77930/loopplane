"""What a stored conversation says, read through the host (ADR 0029 D1)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from loopplane.checkpoint.records import (
    AssistantMessageRecord,
    AssistantMessageRecordPayload,
    CheckpointRecord,
    ReplacementDecisionRecord,
    ReplacementDecisionRecordPayload,
    SessionMetaPayload,
    SessionMetaRecord,
    ToolResultRecord,
    ToolResultRecordPayload,
    UserInputRecord,
    UserInputRecordPayload,
)
from loopplane.context import RunContext
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig, ToolSpec
from loopplane.model import (
    ModelIncrement,
    ModelRequest,
    OutputBlock,
    ScriptedModel,
    ScriptedTurn,
    TextBlock,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
)
from loopplane.model.content import (
    DocumentBlock,
    ImageBlock,
    SummaryDigest,
    SummaryMarkerBlock,
    ToolCallBlock,
    ToolResultBlock,
)
from tests.webapi_helpers import ECHO_TOOL, tool_then_text_model

pytestmark = pytest.mark.anyio

_AT = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
_NOT_ITEMS = {"session-meta", "replacement-decision"}


@pytest.fixture(params=["file", "sqlite"])
def backend(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def _host(
    root: Path,
    backend: str,
    *,
    model: Any = None,
    tools: tuple[ToolSpec, ...] = (),
) -> LoopPlaneHost:
    return LoopPlaneHost(
        RuntimeConfig(
            model=model
            or ScriptedModel(script=[ScriptedTurn()], context_capacity=100_000),
            tools=tools,
            storage=StorageConfig(checkpoint_backend=backend, root=root / "store"),
        ),
        working_scope=root,
    )


async def _discard(_event: object) -> None:
    return None


def _records(host: LoopPlaneHost, session_id: str) -> list[CheckpointRecord]:
    store = host._assembled.checkpoint_store
    assert store is not None
    return store.load(session_id)[0]


async def _append(host: LoopPlaneHost, *records: CheckpointRecord) -> None:
    store = host._assembled.checkpoint_store
    assert store is not None
    for record in records:
        await store.append(record)


def _envelope(sequence: int) -> dict[str, Any]:
    return {"session_id": "stored", "sequence": sequence, "recorded_at": _AT}


def _shape(item: Any) -> tuple[Any, ...]:
    data = asdict(item)
    if "role" in data:
        return (data["role"], list(data["blocks"]))
    return ("ended", data["termination_reason"], data["turns_taken"])


def _text(text: str) -> dict[str, str]:
    return {"kind": "text", "text": text}


def _tool(name: str, handler: Callable[..., Any]) -> ToolSpec:
    return ToolSpec(
        descriptor=ToolDescriptor(
            name=name,
            description="A test tool.",
            input_schema={"type": "object", "properties": {}},
            read_only=True,
        ),
        handler=handler,
    )


def _calls(name: str) -> ScriptedModel:
    return ScriptedModel(
        script=[
            ScriptedTurn(
                increments=[ToolCallRequest(call_id="c1", tool_name=name, input={})],
                stop_reason="tool-use",
            ),
            ScriptedTurn(increments=[TextIncrement(text="done")]),
        ],
        context_capacity=100_000,
    )


async def test_a_run_gives_every_message_and_how_it_ended(
    tmp_path: Path, backend: str
) -> None:
    writer = _host(tmp_path, backend, model=tool_then_text_model(), tools=(ECHO_TOOL,))
    session_id = (await writer.run("say hello", _discard)).session_id

    items = _host(tmp_path, backend).list_session_messages(session_id)

    assert items is not None
    stored = [
        record
        for record in _records(writer, session_id)
        if record.record_kind not in _NOT_ITEMS
    ]
    assert [(item.position, item.recorded_at) for item in items] == [
        (record.sequence, record.recorded_at) for record in stored
    ]
    assert [_shape(item) for item in items] == [
        ("user", [_text("say hello")]),
        (
            "assistant",
            [
                _text("using a tool"),
                {
                    "kind": "tool-call",
                    "call_id": "c1",
                    "tool_name": "echo",
                    "input": {"text": "hello"},
                },
            ],
        ),
        (
            "tool",
            [
                {
                    "kind": "tool-result",
                    "call_id": "c1",
                    "outcome": "success",
                    "outputs": (_text("hello"),),
                    "error": None,
                    "artifact_reference": None,
                }
            ],
        ),
        ("assistant", [_text("done")]),
        ("ended", "natural-completion", 2),
    ]


async def test_a_large_result_names_its_artifact(tmp_path: Path, backend: str) -> None:
    async def big(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        return [TextBlock(text="X" * 200_000)]

    writer = _host(tmp_path, backend, model=_calls("big"), tools=(_tool("big", big),))
    session_id = (await writer.run("go", _discard)).session_id
    reader = _host(tmp_path, backend)

    items = reader.list_session_messages(session_id)

    assert items is not None
    result = asdict(items[2])["blocks"][0]
    reference = result["artifact_reference"]
    assert reference is not None
    assert reader.retrieve_artifact(session_id, reference) == "X" * 200_000
    assert len(result["outputs"][0]["text"]) < 200_000


async def test_a_failed_result_carries_its_error(tmp_path: Path, backend: str) -> None:
    async def broken(
        call_input: dict[str, object], context: RunContext
    ) -> list[OutputBlock]:
        raise ValueError("boom")

    writer = _host(
        tmp_path, backend, model=_calls("broken"), tools=(_tool("broken", broken),)
    )
    session_id = (await writer.run("go", _discard)).session_id
    stored = next(
        record.payload.block
        for record in _records(writer, session_id)
        if isinstance(record, ToolResultRecord)
    )
    assert stored.error is not None

    items = _host(tmp_path, backend).list_session_messages(session_id)

    assert items is not None
    result = asdict(items[2])["blocks"][0]
    assert result["outcome"] == "failure"
    assert result["error"] == {
        "category": stored.error.category,
        "reason": stored.error.reason,
    }


class _CancelsMidAnswer:
    """Streams part of an answer and then has the run cancelled."""

    def __init__(self) -> None:
        self.cancel: Callable[[], None] = lambda: None

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.cancel()
        yield TextIncrement(text="half an ans")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


async def test_a_cancelled_run_keeps_its_partial_text(
    tmp_path: Path, backend: str
) -> None:
    model = _CancelsMidAnswer()
    writer = _host(tmp_path, backend, model=model)
    async with writer.session(_discard) as session:
        model.cancel = session.cancel
        session_id = session.session_id
        await session.submit("go")

    items = _host(tmp_path, backend).list_session_messages(session_id)

    assert items is not None
    assert [_shape(item) for item in items] == [
        ("user", [_text("go")]),
        ("assistant", [_text("half an ans")]),
        ("ended", "cancelled", 0),
    ]


async def test_media_and_signatures_cannot_be_reached(
    tmp_path: Path, backend: str
) -> None:
    picture, paper, signature = "UElDVFVSRQ==", "UEFQRVI=", "opaque-signature-value"
    writer = _host(tmp_path, backend)
    await _append(
        writer,
        UserInputRecord(
            **_envelope(1),
            payload=UserInputRecordPayload(
                blocks=[
                    ImageBlock(media=picture, format="image/png"),
                    DocumentBlock(
                        media=paper, format="application/pdf", name="plan.pdf"
                    ),
                    TextBlock(text="look"),
                ]
            ),
        ),
        AssistantMessageRecord(
            **_envelope(2),
            payload=AssistantMessageRecordPayload(
                blocks=[
                    ToolCallBlock(
                        call_id="c1",
                        tool_name="draw",
                        input={},
                        provider_signature=signature,
                    )
                ]
            ),
        ),
        ToolResultRecord(
            **_envelope(3),
            payload=ToolResultRecordPayload(
                block=ToolResultBlock(
                    call_id="c1",
                    outcome="success",
                    outputs=[ImageBlock(media=picture, format="image/jpeg")],
                )
            ),
        ),
    )

    items = _host(tmp_path, backend).list_session_messages("stored")

    assert items is not None
    assert asdict(items[0])["blocks"] == (
        {"kind": "image", "format": "image/png"},
        {"kind": "document", "format": "application/pdf", "name": "plan.pdf"},
        _text("look"),
    )
    assert asdict(items[2])["blocks"][0]["outputs"] == (
        {"kind": "image", "format": "image/jpeg"},
    )
    reachable = repr(items) + repr([asdict(item) for item in items])
    for secret in (picture, paper, signature):
        assert secret not in reachable


async def test_what_is_no_message_gives_no_item(tmp_path: Path, backend: str) -> None:
    writer = _host(tmp_path, backend)
    # No run ending: the process was stopped inside this run.
    await _append(
        writer,
        SessionMetaRecord(**_envelope(1), payload=SessionMetaPayload(created_at=_AT)),
        UserInputRecord(
            **_envelope(2),
            payload=UserInputRecordPayload(
                blocks=[
                    SummaryMarkerBlock(digest=SummaryDigest(turn_count=1)),
                    TextBlock(text="go"),
                ]
            ),
        ),
        ReplacementDecisionRecord(
            **_envelope(3),
            payload=ReplacementDecisionRecordPayload(
                artifact_reference="ref",
                replaced_call_id="c1",
                preview="preview",
                decided_at=_AT,
            ),
        ),
        AssistantMessageRecord(
            **_envelope(4),
            payload=AssistantMessageRecordPayload(blocks=[TextBlock(text="so far")]),
        ),
    )

    items = _host(tmp_path, backend).list_session_messages("stored")

    assert items is not None
    assert [(item.position, _shape(item)) for item in items] == [
        (2, ("user", [_text("go")])),
        (4, ("assistant", [_text("so far")])),
    ]


async def test_an_unknown_conversation_is_empty(tmp_path: Path, backend: str) -> None:
    assert _host(tmp_path, backend).list_session_messages("nobody") == ()


async def test_a_host_that_stores_nothing_says_so(tmp_path: Path) -> None:
    host = LoopPlaneHost(
        RuntimeConfig(model=tool_then_text_model(), tools=(ECHO_TOOL,)),
        working_scope=tmp_path,
    )
    session_id = (await host.run("go", _discard)).session_id

    assert host.list_session_messages(session_id) is None


class _LooksWhileItAnswers:
    """Records what ``is_running`` says during a turn."""

    def __init__(self) -> None:
        self.look: Callable[[], bool] = lambda: False
        self.seen: bool | None = None

    def context_capacity(self) -> int:
        return 100_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        self.seen = self.look()
        yield TextIncrement(text="ok")
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


async def test_is_running_only_while_a_run_is_under_way(tmp_path: Path) -> None:
    model = _LooksWhileItAnswers()
    host = _host(tmp_path, "file", model=model)
    async with host.session(_discard) as session:
        model.look = lambda: host.is_running(session.session_id)
        assert host.is_running(session.session_id) is False
        await session.submit("go")
        assert host.is_running(session.session_id) is False

    assert model.seen is True
    assert host.is_running("nobody") is False


def test_a_tool_input_is_a_copy() -> None:
    from loopplane.host import checkpoint_records_to_session_messages

    record = AssistantMessageRecord(
        **_envelope(1),
        payload=AssistantMessageRecordPayload(
            blocks=[
                ToolCallBlock(
                    call_id="c1", tool_name="t", input={"list": [1], "text": "a"}
                )
            ]
        ),
    )

    items = checkpoint_records_to_session_messages([record])
    view = asdict(items[0])
    items[0].blocks[0].input["list"].append(2)  # type: ignore[union-attr,index]

    assert view["blocks"][0]["input"] == {"list": [1], "text": "a"}
    assert record.payload.blocks[0].input == {"list": [1], "text": "a"}  # type: ignore[union-attr]
