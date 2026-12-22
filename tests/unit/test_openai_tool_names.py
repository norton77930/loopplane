"""Issue #102: provider-safe tool names at the OpenAI-compatible adapter boundary.

The chat-completions API accepts only ``^[a-zA-Z0-9_-]{1,64}$`` as a function name, so
an MCP name ``<server>:<tool>`` or a long one was rejected. The adapter sends the
reversible safe name #39 introduced for Anthropic, with this API's own limit, and maps
a returned call back. Offline: a duck-typed stub client, no SDK, no network.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace as NS
from typing import Any

import pytest

from loopplane.adapters.openai import OpenAIConfig, OpenAIModel
from loopplane.adapters.openai_compat import ollama_model, openrouter_model
from loopplane.model import Message, ModelRequest, ToolCallRequest, ToolDescriptor
from loopplane.model.content import (
    SummaryDigest,
    SummaryMarkerBlock,
    TextBlock,
    ToolCallBlock,
)

pytestmark = pytest.mark.anyio

_SAFE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
_LONG = "server:" + "x" * 100
_LONG_VALID = "y" * 65


class _StubClient:
    """Records each request and answers with one call to ``reply_with``."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply_with: str | None = None
        self.reply_input: dict[str, object] = {"text": "hi"}
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls.append(kwargs)
        return self._stream()

    async def _stream(self) -> AsyncIterator[Any]:
        if self.reply_with is not None:
            function = NS(name=self.reply_with, arguments=json.dumps(self.reply_input))
            call = NS(index=0, id="c1", function=function)
            delta = NS(content=None, tool_calls=[call])
            yield NS(usage=None, choices=[NS(delta=delta, finish_reason="tool_calls")])

    def sent(self) -> list[str]:
        return [tool["function"]["name"] for tool in self.calls[-1]["tools"]]


_MODELS: dict[str, Callable[[_StubClient], OpenAIModel]] = {
    "openai": lambda client: OpenAIModel(OpenAIConfig(model="stub", client=client)),
    "openrouter": lambda client: openrouter_model("stub", client=client),
    "ollama": lambda client: ollama_model("stub", client=client),
}


async def _run(
    client: _StubClient,
    tools: list[str],
    history: list[Message] | None = None,
    provider: str = "openai",
) -> list[ToolCallRequest]:
    request = ModelRequest(
        context=[Message(role="user", blocks=[TextBlock(text="go")]), *(history or [])],
        tools=[
            ToolDescriptor(name=name, description="d", input_schema={"type": "object"})
            for name in tools
        ],
    )
    increments = [i async for i in _MODELS[provider](client).stream_turn(request)]
    return [i for i in increments if isinstance(i, ToolCallRequest)]


def _called(name: str, call_input: dict[str, object]) -> Message:
    block = ToolCallBlock(call_id="c0", tool_name=name, input=call_input)
    return Message(role="assistant", blocks=[block])


@pytest.mark.parametrize("provider", sorted(_MODELS))
async def test_every_name_is_accepted_and_comes_back_as_its_own_tool(
    provider: str,
) -> None:
    client = _StubClient()
    tools = ["echo", "a:b", "a_b", "a.b", _LONG, _LONG + "z", _LONG_VALID, "y" * 64]
    await _run(client, tools, provider=provider)
    sent = client.sent()

    assert all(_SAFE.fullmatch(name) for name in sent)
    assert len(set(sent)) == len(tools)
    # A name the API already accepts is sent as it is.
    assert (sent[0], sent[2], sent[7]) == ("echo", "a_b", "y" * 64)

    for name, wire in zip(tools, sent, strict=True):
        client.reply_with = wire
        [call] = await _run(client, tools, provider=provider)
        assert call.tool_name == name
        assert call.input == {"text": "hi"}


async def test_history_uses_the_sent_name_also_for_a_tool_no_longer_offered() -> None:
    client = _StubClient()
    history = [_called("lab:echo", {}), _called("old:gone", {})]
    await _run(client, ["lab:echo"], history)

    used = [
        call["function"]["name"]
        for message in client.calls[-1]["messages"]
        for call in message.get("tool_calls", [])
    ]
    assert used[0] == client.sent()[0]
    assert all(_SAFE.fullmatch(name) for name in used)


async def test_tool_names_inside_an_input_follow_the_sent_name_both_ways() -> None:
    # spawn_subagent takes a list of tool names; the model knows only the sent ones.
    client = _StubClient()
    tools = ["spawn_subagent", "lab:echo", "a_b"]
    history = [_called("spawn_subagent", {"allowed_tools": ["lab:echo", "a_b"]})]
    await _run(client, tools, history)
    wire = client.sent()[1]
    arguments = client.calls[-1]["messages"][1]["tool_calls"][0]["function"]
    assert json.loads(arguments["arguments"]) == {"allowed_tools": [wire, "a_b"]}

    client.reply_with = "spawn_subagent"
    client.reply_input = {"allowed_tools": [wire, "a_b"], "note": f"use {wire}"}
    [call] = await _run(client, tools)
    assert call.input == {
        "allowed_tools": ["lab:echo", "a_b"],
        "note": f"use {wire}",
    }


async def test_the_summary_of_earlier_turns_lists_the_sent_names() -> None:
    client = _StubClient()
    digest = SummaryDigest(turn_count=2, tool_names=["lab:echo"], excerpts=[])
    summary = Message(role="user", blocks=[SummaryMarkerBlock(digest=digest)])
    await _run(client, ["lab:echo"], [summary])

    text = client.calls[-1]["messages"][1]["content"]
    assert client.sent()[0] in text
    assert "lab:echo" not in text


async def test_an_unknown_returned_name_passes_through_unchanged() -> None:
    client = _StubClient()
    client.reply_with = "not_a_listed_tool"
    [call] = await _run(client, ["echo"])
    assert call.tool_name == "not_a_listed_tool"
