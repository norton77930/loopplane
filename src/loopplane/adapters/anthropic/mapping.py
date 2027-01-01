"""Mapping between the loop's normalized shapes and the Anthropic messages API (020).

Provider events are consumed by duck-typing (``getattr``/``isinstance``), so the mapping
needs no SDK types and is exercised with plain stand-in events.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from loopplane.adapters._tool_names import ToolNameMap
from loopplane.model.boundary import (
    Message,
    ModelIncrement,
    ReasoningIncrement,
    TextIncrement,
    TokenUsage,
    ToolCallRequest,
    ToolDescriptor,
    TurnEnd,
    TurnFinish,
)
from loopplane.model.content import (
    ContentBlock,
    DocumentBlock,
    ImageBlock,
    SummaryMarkerBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
)


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _digest_text(block: SummaryMarkerBlock, names: ToolNameMap) -> str:
    digest = block.digest
    head = f"[summary of {digest.turn_count} earlier turns]"
    if digest.tool_names:
        head += " tools: " + ", ".join(names.to_provider(n) for n in digest.tool_names)
    return "\n".join([head, *digest.excerpts])


_IDENTITY = ToolNameMap()

# The stop reasons that mean the turn was cut off before the model finished.
_OUTPUT_LIMIT_STOPS = frozenset({"max_tokens", "model_context_window_exceeded"})
# What the run's ending says of a stop (ADR 0026). A full context window is not
# the output limit: asking the model to continue would hit it again.
_FINISHES: dict[str, TurnFinish] = {
    "max_tokens": "output-limit",
    "model_context_window_exceeded": "context-too-long",
    "refusal": "declined",
}


def build_tools(
    tools: Iterable[ToolDescriptor], names: ToolNameMap = _IDENTITY
) -> list[dict[str, Any]]:
    return [
        {
            "name": names.to_provider(tool.name),
            "description": tool.description,
            "input_schema": tool.input_schema,
        }
        for tool in tools
    ]


def build_messages(
    context: Iterable[Message], names: ToolNameMap = _IDENTITY
) -> list[dict[str, Any]]:
    return [
        {"role": message.role, "content": _content(message.blocks, names)}
        for message in context
    ]


def _content(
    blocks: Iterable[ContentBlock], names: ToolNameMap
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in blocks:
        if isinstance(block, TextBlock):
            out.append({"type": "text", "text": block.text})
        elif isinstance(block, ImageBlock):
            out.append(_image(block.media, block.format))
        elif isinstance(block, DocumentBlock):
            out.append(_document(block.media, block.format))
        elif isinstance(block, ToolCallBlock):
            out.append(
                {
                    "type": "tool_use",
                    "id": block.call_id,
                    "name": names.to_provider(block.tool_name),
                    "input": names.input_to_provider(block.input),
                }
            )
        elif isinstance(block, ToolResultBlock):
            out.append(_tool_result(block))
        elif isinstance(block, SummaryMarkerBlock):
            out.append({"type": "text", "text": _digest_text(block, names)})
    return out


def _image(media: str, fmt: str) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": fmt, "data": media},
    }


def _document(media: str, fmt: str) -> dict[str, Any]:
    return {
        "type": "document",
        "source": {"type": "base64", "media_type": fmt, "data": media},
    }


def _tool_result(block: ToolResultBlock) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    for output in block.outputs:
        if isinstance(output, TextBlock):
            content.append({"type": "text", "text": output.text})
        elif isinstance(output, ImageBlock):
            content.append(_image(output.media, output.format))
    if not content and block.error is not None:
        content.append({"type": "text", "text": block.error.reason})
    if not content:
        content.append({"type": "text", "text": ""})
    result: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": block.call_id,
        "content": content,
    }
    if block.outcome == "failure":
        result["is_error"] = True
    return result


_CACHE_CONTROL: dict[str, Any] = {"type": "ephemeral"}


def apply_prompt_caching(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Attach Anthropic cache breakpoints to the request's STABLE prefix (040).

    Returns new ``messages``/``tools`` lists with ``cache_control: {"type":
    "ephemeral"}`` attached to the last tool definition (the end of the stable
    tools segment, which renders first) and to the last content block of the
    first message (a stable leading-history prefix) — but never the rolling last
    message. The render order is ``tools -> system -> messages`` and the cache is
    a prefix match, so a breakpoint only pays off on a *stable* boundary; this
    emits at most two markers (well under the Anthropic 4-breakpoint maximum).
    Inputs are not mutated — only the dicts that are marked are copied.
    """

    cached_tools = _mark_last_tool(tools)
    cached_messages = _mark_stable_message_prefix(messages)
    return cached_messages, cached_tools


def _mark_last_tool(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not tools:
        return tools
    marked = list(tools)
    marked[-1] = {**marked[-1], "cache_control": _CACHE_CONTROL}
    return marked


def _mark_stable_message_prefix(
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    # Mark the first message only when there is a later (rolling) message after
    # it, so the breakpoint is never on the rolling tail.
    if len(messages) < 2:
        return messages
    first = messages[0]
    content = first.get("content")
    if not isinstance(content, list) or not content:
        return messages
    new_content = list(content)
    new_content[-1] = {**new_content[-1], "cache_control": _CACHE_CONTROL}
    marked = list(messages)
    marked[0] = {**first, "content": new_content}
    return marked


class AnthropicStreamDecoder:
    """Turns the Anthropic raw message stream into normalized increments.

    Stateful across one turn: text/reasoning deltas yield increments immediately.
    Each ``tool_use`` block becomes a :class:`ToolCallRequest`, held until ``finish``
    because the stop reason, which says whether the turn was cut off, arrives after
    the blocks. ``message_stop`` yields the held calls and the single
    :class:`TurnEnd`.
    """

    def __init__(self, names: ToolNameMap = _IDENTITY) -> None:
        self._names = names
        self._open: dict[int, dict[str, str]] = {}
        self._closed: dict[int, dict[str, str]] = {}
        self._last_block = 0
        self._stop_reason = "end_turn"
        self._input = 0
        self._output = 0
        self._cached = 0
        self._cache_write = 0
        self._thinking = 0
        self._ended = False

    @property
    def ended(self) -> bool:
        return self._ended

    def feed(self, event: object) -> list[ModelIncrement]:
        kind = getattr(event, "type", None)
        if kind == "message_start":
            self._apply_input_usage(event)
            return []
        if kind == "content_block_start":
            self._open_block(event)
            return []
        if kind == "content_block_delta":
            return self._delta(event)
        if kind == "content_block_stop":
            self._close_block(event)
            return []
        if kind == "message_delta":
            self._apply_message_delta(event)
            return []
        if kind == "message_stop":
            self._ended = True
            return self.finish()
        return []

    def finish(self) -> list[ModelIncrement]:
        """The turn's tool calls, in block order, then its :class:`TurnEnd`.

        A block that never got ``content_block_stop`` is released as incomplete.
        """
        out: list[ModelIncrement] = [
            self._tool_call(index, tool)
            for index, tool in sorted({**self._open, **self._closed}.items())
        ]
        out.append(
            TurnEnd(
                stop_reason=self._stop_reason,
                finish=_FINISHES.get(self._stop_reason),
                usage=TokenUsage(
                    input_tokens=self._input,
                    output_tokens=self._output,
                    cached_tokens=self._cached,
                    cache_write_tokens=self._cache_write,
                    reasoning_tokens=self._thinking,
                ),
            )
        )
        return out

    def _apply_input_usage(self, event: object) -> None:
        usage = getattr(getattr(event, "message", None), "usage", None)
        self._cached = _int(getattr(usage, "cache_read_input_tokens", 0))
        self._cache_write = _int(getattr(usage, "cache_creation_input_tokens", 0))
        # Anthropic leaves the cached tokens out of input_tokens; TokenUsage counts
        # everything that was sent (ADR 0033 D2).
        self._input = (
            _int(getattr(usage, "input_tokens", 0)) + self._cached + self._cache_write
        )

    def _open_block(self, event: object) -> None:
        block = getattr(event, "content_block", None)
        index = _int(getattr(event, "index", 0))
        self._last_block = index
        if getattr(block, "type", None) == "tool_use":
            self._open[index] = {
                "id": str(getattr(block, "id", "")),
                "name": str(getattr(block, "name", "")),
                "json": "",
            }

    def _delta(self, event: object) -> list[ModelIncrement]:
        delta = getattr(event, "delta", None)
        kind = getattr(delta, "type", None)
        if kind == "text_delta":
            text = getattr(delta, "text", None)
            if isinstance(text, str) and text:
                return [TextIncrement(text=text)]
        elif kind == "thinking_delta":
            thinking = getattr(delta, "thinking", None)
            if isinstance(thinking, str) and thinking:
                return [ReasoningIncrement(text=thinking)]
        elif kind == "input_json_delta":
            index = _int(getattr(event, "index", 0))
            partial = getattr(delta, "partial_json", None)
            if index in self._open and isinstance(partial, str):
                self._open[index]["json"] += partial
        return []

    def _close_block(self, event: object) -> None:
        index = _int(getattr(event, "index", 0))
        tool = self._open.pop(index, None)
        if tool is not None:
            self._closed[index] = tool

    def _tool_call(self, index: int, tool: dict[str, str]) -> ToolCallRequest:
        # Some compatible servers send a blank or "null" for a call without arguments.
        raw = tool["json"].strip()
        raw = "" if raw == "null" else raw
        parsed: dict[str, object] = {}
        incomplete = index in self._open
        if raw and not incomplete:
            try:
                loaded = json.loads(raw)
            except (ValueError, TypeError):
                loaded = None
            if isinstance(loaded, dict):
                parsed = loaded
            else:
                incomplete = True
        elif not raw and self._stop_reason in _OUTPUT_LIMIT_STOPS:
            # At the output limit, a last block with no argument text may have
            # had arguments that never started to arrive.
            incomplete = incomplete or index == self._last_block
        return ToolCallRequest(
            call_id=tool["id"],
            tool_name=self._names.to_internal(tool["name"]),
            input=self._names.input_to_internal(parsed),
            input_incomplete=incomplete,
        )

    def _apply_message_delta(self, event: object) -> None:
        stop = getattr(getattr(event, "delta", None), "stop_reason", None)
        if isinstance(stop, str):
            self._stop_reason = stop
        usage = getattr(event, "usage", None)
        output = _int(getattr(usage, "output_tokens", 0))
        if output:
            self._output = output
        # A part of output_tokens, not an addition to it.
        details = getattr(usage, "output_tokens_details", None)
        thinking = _int(getattr(details, "thinking_tokens", 0))
        if thinking:
            self._thinking = thinking
