"""Issue #39: provider-safe tool names at the Anthropic adapter boundary.

The internal qualified MCP name ``<server>:<tool>`` is not accepted by the Anthropic
API (``^[a-zA-Z0-9_-]{1,128}$``). The adapter sends a reversible, collision-free safe
name and maps the returned ``tool_use`` name back to the internal one. Offline: a
duck-typed stub client, no SDK, no network.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
from loopplane.model import (
    Message,
    ModelIncrement,
    ModelRequest,
    ToolCallRequest,
    ToolDescriptor,
)
from loopplane.model.content import TextBlock, ToolCallBlock

_SAFE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")


def _tool(name: str) -> ToolDescriptor:
    return ToolDescriptor(name=name, description="d", input_schema={"type": "object"})


async def _aiter(events: list[Any]) -> AsyncIterator[Any]:
    for event in events:
        yield event


class _Messages:
    def __init__(self, owner: _StubClient) -> None:
        self._owner = owner

    async def create(self, **kwargs: Any) -> Any:
        self._owner.calls.append(kwargs)
        ns = SimpleNamespace
        events: list[Any] = [ns(type="message_start", message=ns(usage=ns()))]
        for index, name in enumerate(self._owner.reply_with):
            events += [
                ns(
                    type="content_block_start",
                    index=index,
                    content_block=ns(type="tool_use", id=f"t{index}", name=name),
                ),
                ns(
                    type="content_block_delta",
                    index=index,
                    delta=ns(type="input_json_delta", partial_json='{"text":"hi"}'),
                ),
                ns(type="content_block_stop", index=index),
            ]
        events.append(ns(type="message_stop"))
        return _aiter(events)


class _StubClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply_with: list[str] = []
        self.messages = _Messages(self)


async def _run(
    client: _StubClient, tools: list[str], context: list[Message] | None = None
) -> list[ModelIncrement]:
    model = AnthropicModel(
        AnthropicConfig(model="claude-stub", client=client, prompt_caching=False)
    )
    request = ModelRequest(
        context=context or [Message(role="user", blocks=[TextBlock(text="go")])],
        tools=[_tool(name) for name in tools],
    )
    return [item async for item in model.stream_turn(request)]


def _sent(client: _StubClient) -> list[str]:
    return [tool["name"] for tool in client.calls[0]["tools"]]


@pytest.mark.anyio
async def test_mcp_tool_name_is_safe_on_the_wire_and_mapped_back() -> None:
    client = _StubClient()
    tools = ["echo", "lab:lab_echo", "lab:read_resource"]
    # First pass: learn what the adapter sends for the colon tool.
    await _run(client, tools)
    sent = _sent(client)
    assert all(_SAFE.match(name) for name in sent)
    assert sent[0] == "echo"  # an already-valid name is sent unchanged
    assert len(set(sent)) == len(tools)

    # The model answers under the SENT name: it must dispatch to the original tool.
    client.reply_with = [sent[1]]
    increments = await _run(client, tools)
    calls = [item for item in increments if isinstance(item, ToolCallRequest)]
    assert [call.tool_name for call in calls] == ["lab:lab_echo"]
    assert calls[0].input == {"text": "hi"}


@pytest.mark.anyio
async def test_names_that_sanitize_alike_stay_distinct() -> None:
    client = _StubClient()
    tools = ["a:b", "a_b", "a.b", "a:b:c", "a_b_c", "x" * 200, "x" * 200 + ":y"]
    await _run(client, tools)
    sent = _sent(client)
    assert all(_SAFE.match(name) for name in sent)
    assert len(set(sent)) == len(tools)
    # Valid names stay exactly as they are.
    assert sent[1] == "a_b" and sent[4] == "a_b_c"

    # Every sent name maps back to its own internal name.
    for index, name in enumerate(tools):
        client.reply_with = [sent[index]]
        increments = await _run(client, tools)
        calls = [i for i in increments if isinstance(i, ToolCallRequest)]
        assert [call.tool_name for call in calls] == [name]


@pytest.mark.anyio
async def test_history_tool_calls_use_the_same_sent_name() -> None:
    client = _StubClient()
    history = [
        Message(role="user", blocks=[TextBlock(text="go")]),
        Message(
            role="assistant",
            blocks=[ToolCallBlock(call_id="c1", tool_name="lab:lab_echo", input={})],
        ),
    ]
    await _run(client, ["lab:lab_echo"], history)
    call = client.calls[0]
    used = call["messages"][1]["content"][0]["name"]
    assert used == _sent(client)[0]
    assert _SAFE.match(used)


@pytest.mark.anyio
async def test_unknown_returned_name_passes_through_unchanged() -> None:
    client = _StubClient()
    client.reply_with = ["not_a_listed_tool"]
    increments = await _run(client, ["echo"])
    calls = [item for item in increments if isinstance(item, ToolCallRequest)]
    assert [call.tool_name for call in calls] == ["not_a_listed_tool"]
