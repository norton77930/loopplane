"""Unit 020 US1: Anthropic request mapping and stream decoding."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
from loopplane.adapters.anthropic.mapping import (
    AnthropicStreamDecoder,
    build_messages,
    build_tools,
)
from loopplane.model import (
    Message,
    ModelRequest,
    ReasoningIncrement,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
)
from loopplane.model.content import (
    DocumentBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
)
from tests.integration.provider_stubs import AnthropicStubClient


def test_build_messages_maps_blocks() -> None:
    context = [
        Message(role="user", blocks=[TextBlock(text="hi")]),
        Message(
            role="assistant",
            blocks=[ToolCallBlock(call_id="c1", tool_name="echo", input={"text": "x"})],
        ),
        Message(
            role="user",
            blocks=[
                ToolResultBlock(
                    call_id="c1", outcome="success", outputs=[TextBlock(text="x")]
                )
            ],
        ),
    ]
    messages = build_messages(context)
    assert messages[0] == {"role": "user", "content": [{"type": "text", "text": "hi"}]}
    assert messages[1]["content"][0]["type"] == "tool_use"
    result = messages[2]["content"][0]
    assert result["type"] == "tool_result"
    assert result["tool_use_id"] == "c1"


def test_build_messages_maps_document_block() -> None:
    context = [
        Message(
            role="user",
            blocks=[
                TextBlock(text="read this"),
                DocumentBlock(
                    media="JVBERi0xLjcKJSVFT0Y=",
                    format="application/pdf",
                    name="report.pdf",
                ),
            ],
        )
    ]

    content = build_messages(context)[0]["content"]

    assert content == [
        {"type": "text", "text": "read this"},
        {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": "JVBERi0xLjcKJSVFT0Y=",
            },
        },
    ]


def test_build_tools_maps_descriptor() -> None:
    tool = ToolDescriptor(name="echo", description="d", input_schema={"type": "object"})
    assert build_tools([tool]) == [
        {"name": "echo", "description": "d", "input_schema": {"type": "object"}}
    ]


def test_decoder_text_then_turn_end() -> None:
    ns = SimpleNamespace
    decoder = AnthropicStreamDecoder()
    out: list[object] = []
    out += decoder.feed(
        ns(
            type="message_start",
            message=ns(
                usage=ns(
                    input_tokens=10,
                    cache_read_input_tokens=2,
                    cache_creation_input_tokens=3,
                )
            ),
        )
    )
    out += decoder.feed(
        ns(type="content_block_start", index=0, content_block=ns(type="text"))
    )
    out += decoder.feed(
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="text_delta", text="Hello"),
        )
    )
    out += decoder.feed(ns(type="content_block_stop", index=0))
    out += decoder.feed(
        ns(
            type="message_delta",
            delta=ns(stop_reason="end_turn"),
            usage=ns(output_tokens=5),
        )
    )
    out += decoder.feed(ns(type="message_stop"))

    assert [type(item) for item in out] == [TextIncrement, TurnEnd]
    assert isinstance(out[0], TextIncrement) and out[0].text == "Hello"
    end = out[1]
    assert isinstance(end, TurnEnd)
    # Everything that was sent; the cached and written tokens are parts of it.
    assert end.usage.input_tokens == 15
    assert end.usage.output_tokens == 5
    assert end.usage.cached_tokens == 2
    assert end.usage.cache_write_tokens == 3
    assert decoder.ended


def test_decoder_reasoning_and_tool_call() -> None:
    ns = SimpleNamespace
    decoder = AnthropicStreamDecoder()
    decoder.feed(ns(type="message_start", message=ns(usage=ns(input_tokens=1))))
    decoder.feed(
        ns(type="content_block_start", index=0, content_block=ns(type="thinking"))
    )
    reasoning = decoder.feed(
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="thinking_delta", thinking="hmm"),
        )
    )
    assert [type(item) for item in reasoning] == [ReasoningIncrement]
    decoder.feed(ns(type="content_block_stop", index=0))
    decoder.feed(
        ns(
            type="content_block_start",
            index=1,
            content_block=ns(type="tool_use", id="t1", name="echo"),
        )
    )
    decoder.feed(
        ns(
            type="content_block_delta",
            index=1,
            delta=ns(type="input_json_delta", partial_json='{"text":'),
        )
    )
    decoder.feed(
        ns(
            type="content_block_delta",
            index=1,
            delta=ns(type="input_json_delta", partial_json='"hi"}'),
        )
    )
    assert decoder.feed(ns(type="content_block_stop", index=1)) == []  # held
    *calls, _end = decoder.feed(ns(type="message_stop"))
    assert len(calls) == 1
    call = calls[0]
    assert isinstance(call, ToolCallRequest)
    assert call.call_id == "t1"
    assert call.tool_name == "echo"
    assert call.input == {"text": "hi"}


def _tool_block(index: int, raw: str, *, stopped: bool = True) -> list[Any]:
    ns = SimpleNamespace
    events = [
        ns(
            type="content_block_start",
            index=index,
            content_block=ns(type="tool_use", id=f"t{index}", name="echo"),
        ),
        ns(
            type="content_block_delta",
            index=index,
            delta=ns(type="input_json_delta", partial_json=raw),
        ),
    ]
    if stopped:
        events.append(ns(type="content_block_stop", index=index))
    return events


def _text_block(index: int) -> list[Any]:
    ns = SimpleNamespace
    return [
        ns(type="content_block_start", index=index, content_block=ns(type="text")),
        ns(type="content_block_stop", index=index),
    ]


def _decode(stop_reason: str, *blocks: list[Any]) -> list[tuple[str, object, bool]]:
    ns = SimpleNamespace
    decoder = AnthropicStreamDecoder()
    events = [event for block in blocks for event in block]
    events += [
        ns(type="message_delta", delta=ns(stop_reason=stop_reason), usage=None),
        ns(type="message_stop"),
    ]
    out = [item for event in events for item in decoder.feed(event)]
    assert isinstance(out[-1], TurnEnd)
    return [
        (item.call_id, item.input, item.input_incomplete)
        for item in out
        if isinstance(item, ToolCallRequest)
    ]


@pytest.mark.parametrize("raw", ['{"text": "h', "[1]", "nul"])
def test_decoder_marks_arguments_that_are_not_an_object(raw: str) -> None:
    assert _decode("tool_use", _tool_block(0, raw)) == [("t0", {}, True)]


@pytest.mark.parametrize("raw", ["", " ", "null"])
def test_decoder_empty_arguments_are_a_call_with_no_arguments(raw: str) -> None:
    assert _decode("tool_use", _tool_block(0, raw)) == [("t0", {}, False)]


@pytest.mark.parametrize("stop", ["max_tokens", "model_context_window_exceeded"])
def test_decoder_marks_only_the_last_block_of_a_cut_turn(stop: str) -> None:
    calls = _decode(stop, _tool_block(0, ""), _tool_block(1, ""))
    assert calls == [("t0", {}, False), ("t1", {}, True)]
    assert _decode(stop, _tool_block(0, ""), _text_block(1)) == [("t0", {}, False)]


def test_decoder_keeps_a_complete_call_and_the_order_in_a_cut_turn() -> None:
    calls = _decode(
        "max_tokens", _tool_block(0, '{"text": "a"}'), _tool_block(1, '{"te')
    )
    assert calls == [("t0", {"text": "a"}, False), ("t1", {}, True)]


def test_decoder_releases_a_block_left_open_as_incomplete() -> None:
    calls = _decode(
        "max_tokens",
        _tool_block(0, '{"text": "a"}'),
        _tool_block(1, '{"text": "b"}', stopped=False),
    )
    assert calls == [("t0", {"text": "a"}, False), ("t1", {}, True)]


@pytest.mark.anyio
async def test_a_stream_closed_without_message_stop_keeps_its_calls() -> None:
    client = AnthropicStubClient(
        [[*_tool_block(0, '{"text": "a"}'), *_tool_block(1, "{", stopped=False)]]
    )
    model = AnthropicModel(AnthropicConfig(model="claude-stub", client=client))

    out = [item async for item in model.stream_turn(ModelRequest(context=[]))]

    assert [type(item) for item in out] == [ToolCallRequest, ToolCallRequest, TurnEnd]
    assert [
        (item.call_id, item.input, item.input_incomplete)
        for item in out
        if isinstance(item, ToolCallRequest)
    ] == [("t0", {"text": "a"}, False), ("t1", {}, True)]


def _usage_after(*deltas: Any) -> TokenUsage:
    ns = SimpleNamespace
    decoder = AnthropicStreamDecoder()
    decoder.feed(ns(type="message_start", message=ns(usage=ns(input_tokens=10))))
    for usage in deltas:
        decoder.feed(
            ns(type="message_delta", delta=ns(stop_reason="end_turn"), usage=usage)
        )
    end = decoder.feed(ns(type="message_stop"))[-1]
    assert isinstance(end, TurnEnd)
    return end.usage


def test_decoder_counts_thinking_tokens_as_a_part_of_the_output() -> None:
    ns = SimpleNamespace
    usage = _usage_after(
        ns(output_tokens=20, output_tokens_details=ns(thinking_tokens=12))
    )

    assert usage == TokenUsage(input_tokens=10, output_tokens=20, reasoning_tokens=12)


@pytest.mark.parametrize(
    "details",
    [
        {},
        {"output_tokens_details": None},
        {"output_tokens_details": SimpleNamespace()},
        {"output_tokens_details": SimpleNamespace(thinking_tokens=None)},
        {"output_tokens_details": SimpleNamespace(thinking_tokens="12")},
        {"output_tokens_details": SimpleNamespace(thinking_tokens=1.5)},
    ],
)
def test_decoder_counts_no_thinking_tokens_it_cannot_read(
    details: dict[str, object],
) -> None:
    usage = _usage_after(SimpleNamespace(output_tokens=20, **details))

    assert usage == TokenUsage(input_tokens=10, output_tokens=20)


async def _request_of(**config: Any) -> dict[str, Any]:
    client = AnthropicStubClient([[]])
    model = AnthropicModel(
        AnthropicConfig(model="claude-stub", client=client, **config)
    )
    request = ModelRequest(
        context=[Message(role="user", blocks=[TextBlock(text="hi")])],
        tools=[
            ToolDescriptor(
                name="echo", description="d", input_schema={"type": "object"}
            )
        ],
    )
    async for _ in model.stream_turn(request):
        pass
    (kwargs,) = client.calls
    return kwargs


_PLAIN_REQUEST: dict[str, Any] = {
    "model": "claude-stub",
    "max_tokens": 4096,
    "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
    "stream": True,
    "tools": [
        {
            "name": "echo",
            "description": "d",
            "input_schema": {"type": "object"},
            "cache_control": {"type": "ephemeral"},
        }
    ],
}


@pytest.mark.anyio
async def test_the_request_asks_for_no_thinking_by_default() -> None:
    assert await _request_of() == _PLAIN_REQUEST
    assert await _request_of(thinking_display=None) == _PLAIN_REQUEST


@pytest.mark.anyio
async def test_thinking_display_asks_for_a_readable_summary() -> None:
    assert await _request_of(thinking_display="summarized") == {
        **_PLAIN_REQUEST,
        "thinking": {"type": "adaptive", "display": "summarized"},
    }


@pytest.mark.parametrize("value", ["omitted", "adaptive", "", True])
def test_an_unknown_thinking_display_is_refused(value: Any) -> None:
    with pytest.raises(ValueError, match="thinking_display"):
        AnthropicConfig(model="claude-stub", thinking_display=value)


def _summary_block() -> list[Any]:
    ns = SimpleNamespace
    return [
        ns(
            type="content_block_start",
            index=0,
            content_block=ns(type="thinking", thinking="", signature=""),
        ),
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="thinking_delta", thinking="I should greet."),
        ),
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="signature_delta", signature="opaque-signature"),
        ),
        ns(type="content_block_stop", index=0),
    ]


def _decode_after_summary(*events: Any) -> list[object]:
    decoder = AnthropicStreamDecoder()
    stream = [*_summary_block(), *events, SimpleNamespace(type="message_stop")]
    return [item for event in stream for item in decoder.feed(event)]


def test_a_thinking_summary_stays_out_of_the_text() -> None:
    ns = SimpleNamespace
    out = _decode_after_summary(
        ns(type="content_block_start", index=1, content_block=ns(type="text")),
        ns(
            type="content_block_delta",
            index=1,
            delta=ns(type="text_delta", text="Hello"),
        ),
        ns(type="content_block_stop", index=1),
    )

    assert out[:-1] == [
        ReasoningIncrement(text="I should greet."),
        TextIncrement(text="Hello"),
    ]
    assert isinstance(out[-1], TurnEnd)


def test_a_thinking_summary_stays_out_of_the_tool_arguments() -> None:
    out = _decode_after_summary(*_tool_block(1, '{"text": "hi"}'))

    assert out[:-1] == [
        ReasoningIncrement(text="I should greet."),
        ToolCallRequest(call_id="t1", tool_name="echo", input={"text": "hi"}),
    ]
    assert isinstance(out[-1], TurnEnd)
