"""The model boundary: the loop's single model-facing seam
(contracts/model-boundary.md).

Deliberately minimal: provider integrations are not a phase-1 deliverable.
The boundary exists so the loop has exactly one model-facing interface and so
tests can substitute it completely.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol, cast, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from loopplane.model.content import ContentBlock


class _Shape(BaseModel):
    model_config = ConfigDict(frozen=True)


class TokenUsage(_Shape):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0


class GenerationLimits(_Shape):
    max_output_tokens: int | None = None


class Message(_Shape):
    """One entry of the assembled context handed to the model."""

    role: Literal["user", "assistant"]
    blocks: list[ContentBlock]


class ToolDescriptor(_Shape):
    """The registered identity of a tool (data-model.md: Tool Descriptor)."""

    name: str
    description: str
    input_schema: dict[str, object]
    concurrency_safe: bool = False
    read_only: bool = False
    network: bool = False
    source: str = "internal"


class ModelRequest(_Shape):
    context: list[Message]
    tools: list[ToolDescriptor] = []
    limits: GenerationLimits = GenerationLimits()
    # Optional JSON schema constraining the model's response (spec 045). Default
    # None = unconstrained (byte-identical to pre-045). An adapter that supports
    # native structured output maps this to the provider's request; others ignore
    # it (the web/API layer rejects a schema for a non-supporting model upfront).
    output_schema: dict[str, object] | None = None


class TextIncrement(_Shape):
    text: str


class ReasoningIncrement(_Shape):
    text: str


class ToolCallRequest(_Shape):
    """A tool-call request as the model emitted it; the input is raw and is
    validated later by the Gateway.

    ``input_incomplete`` is set by a provider adapter when the arguments did not
    arrive whole; ``input`` is then empty and the Gateway refuses the call.
    """

    call_id: str
    tool_name: str
    input: dict[str, object]
    provider_signature: str | None = Field(default=None, min_length=1)
    input_incomplete: bool = False

    @model_serializer(mode="wrap")
    def _serialize(self, handler: Any) -> dict[str, Any]:
        data = cast(dict[str, Any], handler(self))
        if self.provider_signature is None:
            data.pop("provider_signature", None)
        if not self.input_incomplete:
            data.pop("input_incomplete", None)
        return data


class TurnEnd(_Shape):
    stop_reason: str
    usage: TokenUsage


ModelIncrement = TextIncrement | ReasoningIncrement | ToolCallRequest | TurnEnd


class ContextOverflowError(Exception):
    """Distinct signal: the assembled context exceeds the model's capacity,
    so the loop can compact and retry exactly once (FR-008).
    """


@runtime_checkable
class ModelBoundary(Protocol):
    def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]: ...

    def context_capacity(self) -> int: ...
