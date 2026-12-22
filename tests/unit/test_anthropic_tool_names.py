"""Issue #39: provider-safe tool names at the Anthropic adapter boundary.

The internal qualified MCP name ``<server>:<tool>`` is not accepted by the Anthropic
API (``^[a-zA-Z0-9_-]{1,128}$``). The adapter sends a reversible, collision-free safe
name and maps the returned ``tool_use`` name back to the internal one. Offline: a
duck-typed stub client, no SDK, no network.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from loopplane.adapters._tool_names import ToolNameMap
from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
from loopplane.adapters.anthropic.mapping import build_messages
from loopplane.model import (
    Message,
    ModelIncrement,
    ModelRequest,
    ToolCallRequest,
    ToolDescriptor,
)
from loopplane.model.content import (
    SummaryDigest,
    SummaryMarkerBlock,
    TextBlock,
    ToolCallBlock,
)

_SAFE = re.compile(r"[a-zA-Z0-9_-]{1,128}")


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
                    delta=ns(
                        type="input_json_delta", partial_json=self._owner.reply_input
                    ),
                ),
                ns(type="content_block_stop", index=index),
            ]
        events.append(ns(type="message_stop"))
        return _aiter(events)


class _StubClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply_with: list[str] = []
        self.reply_input = '{"text":"hi"}'
        self.messages = _Messages(self)


async def _run(
    client: _StubClient,
    tools: list[str],
    context: list[Message] | None = None,
    caching: bool = False,
) -> list[ModelIncrement]:
    model = AnthropicModel(
        AnthropicConfig(model="claude-stub", client=client, prompt_caching=caching)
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
    assert all(_SAFE.fullmatch(name) for name in sent)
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
    assert all(_SAFE.fullmatch(name) for name in sent)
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
    assert _SAFE.fullmatch(used)


@pytest.mark.anyio
async def test_unknown_returned_name_passes_through_unchanged() -> None:
    client = _StubClient()
    client.reply_with = ["not_a_listed_tool"]
    increments = await _run(client, ["echo"])
    calls = [item for item in increments if isinstance(item, ToolCallRequest)]
    assert [call.tool_name for call in calls] == ["not_a_listed_tool"]


@pytest.mark.anyio
async def test_wire_names_inside_tool_input_are_mapped_back() -> None:
    client = _StubClient()
    tools = ["spawn_subagent", "lab:lab_echo", "a_b"]
    await _run(client, tools)
    wire = _sent(client)[1]
    assert wire != "lab:lab_echo"

    # spawn_subagent-style input: a tool-name list, nested, plus ordinary text that
    # merely looks like a name and a name that was never rewritten.
    client.reply_with = ["spawn_subagent"]
    client.reply_input = json.dumps(
        {
            "allowed_tools": [wire, "a_b"],
            "nested": {"tools": [wire]},
            "note": f"use {wire} today",
            "n": 3,
        }
    )
    increments = await _run(client, tools)
    call = next(i for i in increments if isinstance(i, ToolCallRequest))
    assert call.input == {
        "allowed_tools": ["lab:lab_echo", "a_b"],
        "nested": {"tools": ["lab:lab_echo"]},
        "note": f"use {wire} today",
        "n": 3,
    }


@pytest.mark.anyio
async def test_history_tool_call_input_names_use_the_wire_form() -> None:
    client = _StubClient()
    history = [
        Message(role="user", blocks=[TextBlock(text="go")]),
        Message(
            role="assistant",
            blocks=[
                ToolCallBlock(
                    call_id="c1",
                    tool_name="spawn_subagent",
                    input={"allowed_tools": ["lab:lab_echo", "echo"]},
                )
            ],
        ),
    ]
    await _run(client, ["spawn_subagent", "lab:lab_echo", "echo"], history)
    wire = _sent(client)[1]
    sent_input = client.calls[0]["messages"][1]["content"][0]["input"]
    assert sent_input == {"allowed_tools": [wire, "echo"]}


@pytest.mark.anyio
async def test_history_call_to_a_tool_absent_from_the_request_is_safe() -> None:
    client = _StubClient()
    history = [
        Message(role="user", blocks=[TextBlock(text="go")]),
        Message(
            role="assistant",
            blocks=[ToolCallBlock(call_id="c1", tool_name="old:gone", input={})],
        ),
    ]
    await _run(client, ["echo"], history)
    used = client.calls[0]["messages"][1]["content"][0]["name"]
    assert _SAFE.fullmatch(used)
    assert used == ToolNameMap(["old:gone"]).to_provider("old:gone")


def test_wire_name_is_stable_across_tool_sets_and_order() -> None:
    names = ["lab:lab_echo", "lab:other", "a_b", "x:y"]
    expected = {n: ToolNameMap(names).to_provider(n) for n in names}
    for subset in (names[::-1], names[:2], ["lab:lab_echo"], ["x:y", "lab:lab_echo"]):
        mapped = ToolNameMap(subset)
        assert all(mapped.to_provider(n) == expected[n] for n in subset)


def test_clash_with_a_valid_name_is_rehashed_deterministically() -> None:
    internal = "a:b"
    taken = ToolNameMap([internal]).to_provider(internal)
    assert taken != internal
    # A real tool already owns the name the hash would give: it keeps it, and the
    # colon name moves to another distinct, safe, reversible name.
    mapped = ToolNameMap([internal, taken])
    assert mapped.to_provider(taken) == taken
    moved = mapped.to_provider(internal)
    assert moved not in (taken, internal)
    assert _SAFE.fullmatch(moved)
    assert mapped.to_internal(moved) == internal
    assert mapped.to_internal(taken) == taken
    assert ToolNameMap([taken, internal]).to_provider(internal) == moved


def test_summary_digest_lists_wire_names() -> None:
    digest = SummaryDigest(turn_count=2, tool_names=["lab:lab_echo"], excerpts=[])
    names = ToolNameMap(["lab:lab_echo"])
    context = [Message(role="user", blocks=[SummaryMarkerBlock(digest=digest)])]
    text = build_messages(context, names)[0]["content"][0]["text"]
    assert names.to_provider("lab:lab_echo") in text
    assert "lab:lab_echo" not in text


@pytest.mark.anyio
async def test_prompt_caching_on_keeps_safe_names_and_mapping() -> None:
    client = _StubClient()
    tools = ["echo", "lab:lab_echo"]
    await _run(client, tools, caching=True)
    sent = _sent(client)
    assert all(_SAFE.fullmatch(name) for name in sent)
    assert client.calls[0]["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    client.reply_with = [sent[1]]
    increments = await _run(client, tools, caching=True)
    calls = [i for i in increments if isinstance(i, ToolCallRequest)]
    assert [c.tool_name for c in calls] == ["lab:lab_echo"]
