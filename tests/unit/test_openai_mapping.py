"""Unit 020 US1: OpenAI request mapping and stream decoding."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from loopplane.adapters.openai.mapping import (
    OpenAIStreamDecoder,
    UnsupportedContentError,
    build_messages,
    build_tools,
)
from loopplane.model import (
    Message,
    TextIncrement,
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


def test_build_messages_tool_result_is_tool_role() -> None:
    context = [
        Message(
            role="user",
            blocks=[
                ToolResultBlock(
                    call_id="c1", outcome="success", outputs=[TextBlock(text="pong")]
                )
            ],
        )
    ]
    assert build_messages(context) == [
        {"role": "tool", "tool_call_id": "c1", "content": "pong"}
    ]


def test_build_messages_assistant_tool_call() -> None:
    context = [
        Message(
            role="assistant",
            blocks=[
                TextBlock(text="ok"),
                ToolCallBlock(call_id="c1", tool_name="echo", input={"text": "x"}),
            ],
        )
    ]
    message = build_messages(context)[0]
    assert message["role"] == "assistant"
    assert message["content"] == "ok"
    call = message["tool_calls"][0]
    assert call["function"]["name"] == "echo"
    assert json.loads(call["function"]["arguments"]) == {"text": "x"}


def test_build_messages_rejects_document_blocks_public_safe() -> None:
    payload = "JVBERi0xLjcKJSVFT0Y="
    private_name = "".join(["C", ":\\", "private\\", "sec", "ret-report.pdf"])
    document = DocumentBlock.model_construct(
        kind="document",
        media=payload,
        format="application/pdf",
        name=private_name,
    )
    context = [
        Message(
            role="user",
            blocks=[TextBlock(text="read"), document],
        )
    ]

    with pytest.raises(UnsupportedContentError) as excinfo:
        build_messages(context)

    message = str(excinfo.value)
    assert "document input is not supported" in message
    assert payload not in message
    assert private_name not in message
    assert ("sec" + "ret") not in message.lower()
    assert ("pass" + "word") not in message.lower()
    assert ("tok" + "en") not in message.lower()


def test_build_messages_rejects_document_inside_tool_result_message() -> None:
    document = DocumentBlock.model_construct(
        kind="document",
        media="JVBERi0xLjcKJSVFT0Y=",
        format="application/pdf",
        name="report.pdf",
    )

    with pytest.raises(UnsupportedContentError):
        build_messages([Message(role="user", blocks=[document])])


def test_build_tools_maps_descriptor() -> None:
    tool = ToolDescriptor(name="echo", description="d", input_schema={"type": "object"})
    assert build_tools([tool]) == [
        {
            "type": "function",
            "function": {
                "name": "echo",
                "description": "d",
                "parameters": {"type": "object"},
            },
        }
    ]


def test_decoder_text_and_usage() -> None:
    ns = SimpleNamespace
    decoder = OpenAIStreamDecoder()
    out: list[object] = []
    out += decoder.feed(
        ns(
            usage=None,
            choices=[
                ns(delta=ns(content="Hello", tool_calls=None), finish_reason=None)
            ],
        )
    )
    out += decoder.feed(
        ns(
            usage=None,
            choices=[
                ns(delta=ns(content=" world", tool_calls=None), finish_reason="stop")
            ],
        )
    )
    out += decoder.feed(
        ns(
            usage=ns(
                prompt_tokens=9,
                completion_tokens=4,
                prompt_tokens_details=ns(cached_tokens=3),
                completion_tokens_details=ns(reasoning_tokens=2),
            ),
            choices=[],
        )
    )
    out += decoder.finish()

    assert [type(item) for item in out] == [TextIncrement, TextIncrement, TurnEnd]
    end = out[-1]
    assert isinstance(end, TurnEnd)
    assert end.stop_reason == "stop"
    assert end.usage.input_tokens == 9
    assert end.usage.output_tokens == 4
    assert end.usage.cached_tokens == 3
    assert end.usage.reasoning_tokens == 2


def test_decoder_reports_cached_tokens_from_usage_chunk() -> None:
    # Spec 040: OpenAI prompt caching is automatic/server-side — the adapter
    # sends no cache parameter — and the cached_tokens it reports already flows
    # into TokenUsage.cached_tokens via the existing stream decoder. (OpenRouter
    # and Ollama inherit this through the reused OpenAIModel + mapping, unit 035.)
    ns = SimpleNamespace
    decoder = OpenAIStreamDecoder()
    decoder.feed(
        ns(
            usage=ns(
                prompt_tokens=100,
                completion_tokens=10,
                prompt_tokens_details=ns(cached_tokens=80),
                completion_tokens_details=None,
            ),
            choices=[ns(delta=ns(content=None, tool_calls=None), finish_reason="stop")],
        )
    )
    end = decoder.finish()[-1]
    assert isinstance(end, TurnEnd)
    assert end.usage.cached_tokens == 80
    # The cached tokens are part of the input, not on top of it (ADR 0033 D2).
    assert end.usage.input_tokens == 100
    assert end.usage.cache_write_tokens == 0


def test_decoder_tool_call_accumulates_arguments() -> None:
    ns = SimpleNamespace
    decoder = OpenAIStreamDecoder()
    decoder.feed(
        ns(
            usage=None,
            choices=[
                ns(
                    delta=ns(
                        content=None,
                        tool_calls=[
                            ns(
                                index=0,
                                id="call_1",
                                function=ns(name="echo", arguments='{"text":'),
                            )
                        ],
                    ),
                    finish_reason=None,
                )
            ],
        )
    )
    decoder.feed(
        ns(
            usage=None,
            choices=[
                ns(
                    delta=ns(
                        content=None,
                        tool_calls=[
                            ns(
                                index=0,
                                id=None,
                                function=ns(name=None, arguments='"hi"}'),
                            )
                        ],
                    ),
                    finish_reason="tool_calls",
                )
            ],
        )
    )
    out = decoder.finish()
    assert [type(item) for item in out] == [ToolCallRequest, TurnEnd]
    call = out[0]
    assert isinstance(call, ToolCallRequest)
    assert call.call_id == "call_1"
    assert call.tool_name == "echo"
    assert call.input == {"text": "hi"}


def _decode(finish: str, *arguments: str) -> list[tuple[str, object, bool]]:
    ns = SimpleNamespace
    decoder = OpenAIStreamDecoder()
    calls = [
        ns(index=i, id=f"c{i}", function=ns(name="echo", arguments=raw))
        for i, raw in enumerate(arguments)
    ]
    decoder.feed(
        ns(
            usage=None,
            choices=[
                ns(delta=ns(content=None, tool_calls=calls), finish_reason=finish)
            ],
        )
    )
    return [
        (item.call_id, item.input, item.input_incomplete)
        for item in decoder.finish()
        if isinstance(item, ToolCallRequest)
    ]


@pytest.mark.parametrize("raw", ['{"text": "h', "[1]", "nul"])
def test_decoder_marks_arguments_that_are_not_an_object(raw: str) -> None:
    assert _decode("tool_calls", raw) == [("c0", {}, True)]


@pytest.mark.parametrize("raw", ["", " ", "null"])
def test_decoder_empty_arguments_are_a_call_with_no_arguments(raw: str) -> None:
    assert _decode("tool_calls", raw) == [("c0", {}, False)]


def test_decoder_marks_only_the_last_call_of_a_cut_turn() -> None:
    assert _decode("length", "", "") == [("c0", {}, False), ("c1", {}, True)]


def test_decoder_keeps_a_complete_call_and_the_order_in_a_cut_turn() -> None:
    assert _decode("length", '{"text": "a"}', '{"te') == [
        ("c0", {"text": "a"}, False),
        ("c1", {}, True),
    ]
