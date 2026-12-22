"""Map the loop's normalized shapes to and from the native Google GenAI API (037).

Gemini's wire format is its own: a request is ``contents`` (a list of role + ``parts``)
plus ``tools`` (``function_declarations``); a streamed response is a sequence of chunks
whose ``candidates[0].content.parts`` carry text / thought / ``function_call`` /
``inline_data``, with a trailing ``usage_metadata``. The mapping emits **plain dicts**
(the SDK accepts dict-shaped ``contents``/``tools``) and consumes the response stream by
**duck-typing** (``getattr``/``isinstance``), so it needs no SDK types and is exercised
with plain stand-in chunks (mirroring the unit-020 adapters).

``thought_signature`` (037, 070): Gemini 3 can require a per-``function_call``
signature echoed back on the next turn. When the provider supplies one, the decoder
stores it as opaque ``provider_signature`` metadata on the normalized tool call and
request mapping replays it on the native part. Older history or unsigned calls still
use Google's official ``"skip_thought_signature_validator"`` sentinel. The metadata
never enters tool-input ``args`` the gateway validates.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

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
    DocumentBlock,
    ImageBlock,
    SummaryMarkerBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
)

# Google's official sentinel to skip thought_signature validation when a real
# per-function_call signature is not preserved (Gemini thought-signatures docs FAQ).
SKIP_THOUGHT_SIGNATURE = "skip_thought_signature_validator"


_DECLINED_FINISHES = frozenset(
    {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}
)


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _digest_text(block: SummaryMarkerBlock) -> str:
    digest = block.digest
    head = f"[summary of {digest.turn_count} earlier turns]"
    if digest.tool_names:
        head += " tools: " + ", ".join(digest.tool_names)
    return "\n".join([head, *digest.excerpts])


def build_tools(tools: Iterable[ToolDescriptor]) -> list[dict[str, Any]]:
    declarations = [
        {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
        }
        for tool in tools
    ]
    if not declarations:
        return []
    return [{"function_declarations": declarations}]


def build_contents(context: Iterable[Message]) -> list[dict[str, Any]]:
    return [
        {
            "role": "model" if message.role == "assistant" else "user",
            "parts": _parts(message.blocks),
        }
        for message in context
    ]


def _parts(blocks: Iterable[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in blocks:
        if isinstance(block, TextBlock):
            out.append({"text": block.text})
        elif isinstance(block, ImageBlock):
            out.append(
                {"inline_data": {"mime_type": block.format, "data": block.media}}
            )
        elif isinstance(block, DocumentBlock):
            out.append(
                {"inline_data": {"mime_type": block.format, "data": block.media}}
            )
        elif isinstance(block, ToolCallBlock):
            part = {
                "function_call": {
                    "name": block.tool_name,
                    "args": block.input,
                },
                # The official multi-turn bypass: when a real per-call signature is
                # absent (old history or provider omitted it), skip validation rather
                # than invent a value or change tool args.
                "thought_signature": block.provider_signature or SKIP_THOUGHT_SIGNATURE,
            }
            out.append(part)
        elif isinstance(block, ToolResultBlock):
            out.append(
                {
                    "function_response": {
                        "name": block.call_id,
                        "response": _tool_result_response(block),
                    }
                }
            )
        elif isinstance(block, SummaryMarkerBlock):
            out.append({"text": _digest_text(block)})
    return out


def _tool_result_response(block: ToolResultBlock) -> dict[str, Any]:
    parts = [output.text for output in block.outputs if isinstance(output, TextBlock)]
    if not parts and block.error is not None:
        parts = [block.error.reason]
    return {"output": "".join(parts)}


class GeminiStreamDecoder:
    """Turns the Gemini chunk stream into normalized increments.

    Stateful across one turn: text/thought parts yield increments immediately, a
    ``function_call`` part accumulates and is emitted (with the single :class:`TurnEnd`)
    by ``finish`` once the stream ends (so the trailing ``usage_metadata`` is included).
    Gemini ``function_call`` parts carry no id, so a stable ``call_<n>`` id is made up.
    """

    def __init__(self) -> None:
        self._calls: list[ToolCallRequest] = []
        self._stop_reason = "stop"
        self._prompt_blocked = False
        self._input = 0
        self._output = 0
        self._cached = 0
        self._reasoning = 0

    def feed(self, chunk: object) -> list[ModelIncrement]:
        self._apply_usage(getattr(chunk, "usage_metadata", None))
        out: list[ModelIncrement] = []
        feedback = getattr(chunk, "prompt_feedback", None)
        blocked = getattr(feedback, "block_reason", None)
        if blocked is not None and not getattr(chunk, "candidates", None):
            self._prompt_blocked = True
        for candidate in getattr(chunk, "candidates", None) or []:
            finish = getattr(candidate, "finish_reason", None)
            if finish is not None:
                self._stop_reason = str(finish)
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                out.extend(self._part(part))
        return out

    def finish(self) -> list[ModelIncrement]:
        out: list[ModelIncrement] = list(self._calls)
        out.append(
            TurnEnd(
                stop_reason=self._stop_reason,
                finish=self._finish(),
                usage=TokenUsage(
                    input_tokens=self._input,
                    output_tokens=self._output,
                    cached_tokens=self._cached,
                    reasoning_tokens=self._reasoning,
                ),
            )
        )
        return out

    def _finish(self) -> TurnFinish | None:
        # The SDK's enum prints as "FinishReason.MAX_TOKENS".
        word = self._stop_reason.rsplit(".", 1)[-1]
        if word == "MAX_TOKENS":
            return "output-limit"
        if self._prompt_blocked or word in _DECLINED_FINISHES:
            return "declined"
        return None

    def _part(self, part: object) -> list[ModelIncrement]:
        call = getattr(part, "function_call", None)
        if call is not None:
            name = getattr(call, "name", None)
            args = getattr(call, "args", None)
            signature = getattr(part, "thought_signature", None)
            self._calls.append(
                ToolCallRequest(
                    call_id=f"call_{len(self._calls)}",
                    tool_name=str(name) if isinstance(name, str) else "",
                    input=dict(args) if isinstance(args, dict) else {},
                    provider_signature=signature
                    if isinstance(signature, str) and signature
                    else None,
                )
            )
            return []
        text = getattr(part, "text", None)
        if isinstance(text, str) and text:
            if getattr(part, "thought", None) is True:
                return [ReasoningIncrement(text=text)]
            return [TextIncrement(text=text)]
        return []

    def _apply_usage(self, usage: object) -> None:
        if usage is None:
            return
        self._input = _int(getattr(usage, "prompt_token_count", 0)) or self._input
        self._output = _int(getattr(usage, "candidates_token_count", 0)) or self._output
        cached = _int(getattr(usage, "cached_content_token_count", 0))
        if cached:
            self._cached = cached
        reasoning = _int(getattr(usage, "thoughts_token_count", 0))
        if reasoning:
            self._reasoning = reasoning
