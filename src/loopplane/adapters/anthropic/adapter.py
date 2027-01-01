"""The Anthropic (Claude) model-provider adapter (020).

Implements the existing model boundary over the Anthropic messages API. The SDK is
reached only through an injected client (built lazily by the config's factory), and the
stream is mapped by duck-typing, so the adapter imports without the ``anthropic`` extra
and is tested offline with a stub client.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from loopplane.adapters._model_errors import (
    ModelProviderError,
    classify_error,
    error_text,
)
from loopplane.adapters._streams import close_reply
from loopplane.adapters._tool_names import ToolNameMap
from loopplane.adapters.anthropic.config import AnthropicConfig
from loopplane.adapters.anthropic.mapping import (
    AnthropicStreamDecoder,
    apply_prompt_caching,
    build_messages,
    build_tools,
)
from loopplane.model.boundary import ContextOverflowError, ModelIncrement, ModelRequest


def _is_overflow(exc: BaseException) -> bool:
    if getattr(exc, "status_code", None) != 400:
        return False
    text = error_text(exc).lower()
    return "too long" in text or ("context" in text and "exceed" in text)


def _translate_error(exc: BaseException) -> BaseException:
    if _is_overflow(exc):
        return ContextOverflowError(
            "anthropic reported the prompt exceeds the model context window"
        )
    return ModelProviderError(
        f"anthropic request failed: {type(exc).__name__}", cause=classify_error(exc)
    )


class AnthropicModel:
    """A :class:`loopplane.model.ModelBoundary` backed by the Anthropic messages API."""

    def __init__(self, config: AnthropicConfig) -> None:
        self._config = config
        self._client: Any = (
            config.client
            if config.client is not None
            else config.client_factory(config.api_key)
        )

    def context_capacity(self) -> int:
        return self._config.context_capacity

    def accepts_media(self) -> bool:
        """Whether this model accepts image input (spec 036; ADR 0001 D5)."""
        return self._config.accepts_media

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        # The API accepts only ^[a-zA-Z0-9_-]{1,128}$ tool names (an MCP tool is
        # ``<server>:<tool>``); send a safe name and map tool_use names back (#39).
        names = ToolNameMap.for_request(request.tools, request.context)
        messages = build_messages(request.context, names)
        tools = build_tools(request.tools, names)
        if self._config.prompt_caching:
            # Attach cache breakpoints to the stable prefix only (spec 040). When
            # disabled, messages/tools stay byte-identical to the pre-caching
            # request.
            messages, tools = apply_prompt_caching(messages, tools)

        kwargs: dict[str, Any] = {
            "model": self._config.model,
            "max_tokens": request.limits.max_output_tokens
            or self._config.max_output_tokens,
            "messages": messages,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = tools
        if self._config.thinking_display is not None:
            kwargs["thinking"] = {
                "type": "adaptive",
                "display": self._config.thinking_display,
            }

        try:
            stream = await self._client.messages.create(**kwargs)
        except Exception as exc:
            raise _translate_error(exc) from exc

        decoder = AnthropicStreamDecoder(names)
        try:
            async for event in stream:
                for increment in decoder.feed(event):
                    yield increment
        except Exception as exc:
            raise _translate_error(exc) from exc
        finally:
            await close_reply(stream)

        if not decoder.ended:
            for increment in decoder.finish():
                yield increment
