"""Unit 020 US1: each adapter drives a real loop (text + tool-use) via a stub client."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
from loopplane.host import LoopPlaneHost, RuntimeConfig

from .conftest import ECHO_TOOL, EventCollector
from .provider_stubs import PROVIDERS, AnthropicStubClient, make_model

pytestmark = pytest.mark.anyio


def _mentions(value: Any, needle: str) -> bool:
    return needle in json.dumps(value, default=str)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_text_turn_streams_and_ends(provider: str) -> None:
    model, client = make_model(provider, [("text", "Hello from the model.")])
    host = LoopPlaneHost(RuntimeConfig(model=model))
    collector = EventCollector()

    outcome = await host.run("hi", collector)

    assert outcome.termination_reason == "natural-completion"
    assert outcome.turns_taken == 1
    assert len(client.calls) == 1
    assert any(
        getattr(event.payload, "text", None) == "Hello from the model."
        for event in collector.events
    )


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_tool_use_round_trip(provider: str) -> None:
    model, client = make_model(
        provider,
        [("tool", "call-1", "echo", {"text": "ping"}), ("text", "done")],
    )
    host = LoopPlaneHost(RuntimeConfig(model=model, tools=(ECHO_TOOL,)))
    collector = EventCollector()

    outcome = await host.run("use the tool", collector)

    assert outcome.termination_reason == "natural-completion"
    assert outcome.turns_taken == 2
    assert len(client.calls) == 2
    # The second model call carried the tool result back to the model. The request
    # field differs by wire format: OpenAI/Anthropic use "messages", Gemini "contents".
    request = client.calls[1]
    conversation = request.get("messages", request.get("contents"))
    assert _mentions(conversation, "ping")
    assert any(
        getattr(event.payload, "outcome", None) == "success"
        for event in collector.events
    )


async def test_a_thinking_summary_is_shown_and_never_sent_back() -> None:
    ns = SimpleNamespace
    first = [
        ns(
            type="content_block_start",
            index=0,
            content_block=ns(type="thinking", thinking="", signature=""),
        ),
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="thinking_delta", thinking="I should echo."),
        ),
        ns(
            type="content_block_delta",
            index=0,
            delta=ns(type="signature_delta", signature="opaque-signature"),
        ),
        ns(type="content_block_stop", index=0),
        ns(
            type="content_block_start",
            index=1,
            content_block=ns(type="tool_use", id="call-1", name="echo"),
        ),
        ns(
            type="content_block_delta",
            index=1,
            delta=ns(type="input_json_delta", partial_json='{"text": "ping"}'),
        ),
        ns(type="content_block_stop", index=1),
        ns(
            type="message_delta",
            delta=ns(stop_reason="tool_use"),
            usage=ns(output_tokens=30, output_tokens_details=ns(thinking_tokens=18)),
        ),
        ns(type="message_stop"),
    ]
    client = AnthropicStubClient([first, [ns(type="message_stop")]])
    model = AnthropicModel(
        AnthropicConfig(
            model="claude-stub", client=client, thinking_display="summarized"
        )
    )
    host = LoopPlaneHost(RuntimeConfig(model=model, tools=(ECHO_TOOL,)))
    collector = EventCollector()

    await host.run("use the tool", collector)

    shown = [
        event.payload.text
        for event in collector.events
        if event.type == "assistant-reasoning-increment"
    ]
    assert shown == ["I should echo."]
    usage = next(
        event.payload.usage
        for event in collector.events
        if event.type == "turn-completed"
    )
    assert (usage.output_tokens, usage.reasoning_tokens) == (30, 18)
    sent = client.calls[1]["messages"]
    assert [block["type"] for block in sent[1]["content"]] == ["tool_use"]
    for leak in ("I should echo.", "opaque-signature"):
        assert not _mentions(sent, leak)
