"""ADR 0026 D2-D4: each provider adapter names why a request failed and how a
reply finished, as a code and never as provider text.

The errors are duck-typed stand-ins for the SDK exceptions, so no SDK is needed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from loopplane.adapters._model_errors import ModelProviderError
from loopplane.host import LoopPlaneHost, RuntimeConfig
from loopplane.model import Message, ModelBoundary, ModelRequest, TextBlock
from loopplane.model.boundary import ContextOverflowError, TurnEnd
from tests.integration.conftest import EventCollector
from tests.integration.provider_stubs import (
    AnthropicStubClient,
    GeminiStubClient,
    OpenAIStubClient,
    _anthropic_events,
    _gemini_chunks,
    _openai_chunks,
    make_failing_model,
)

pytestmark = pytest.mark.anyio

ns = SimpleNamespace

_MARKER = "MARKER-9f3c-do-not-show"


class _ProviderError(Exception):
    """Carries whichever of the SDK attributes a case names."""

    def __init__(self, text: str = "failed", **attributes: Any) -> None:
        message = f"{text} {_MARKER}"
        super().__init__(message)
        self.message = message
        for name, value in attributes.items():
            setattr(self, name, value)


class APIConnectionError(Exception):
    """Same class name as the SDKs' connection error."""


class _APITimeoutError(APIConnectionError):
    pass


def _anthropic(kind: str, status: int | None = 400, text: str = "no") -> Exception:
    body = {"type": "error", "error": {"type": kind, "message": _MARKER}}
    return _ProviderError(text, status_code=status, type=kind, body=body)


def _openai(
    status: int | None, *, code: str | None = None, kind: str | None = None
) -> Exception:
    body = {"message": _MARKER, "type": kind, "code": code}
    return _ProviderError(status_code=status, code=code, type=kind, body=body)


def _gemini(code: int, status: str, text: str = "no") -> Exception:
    return _ProviderError(text, code=code, status=status)


def _wrapped(inner: BaseException) -> Exception:
    outer = _ProviderError("wrapped")
    outer.__cause__ = inner
    return outer


_CASES: list[tuple[str, str, Exception, str | None]] = [
    # Anthropic: the body's error type.
    ("anthropic", "auth", _anthropic("authentication_error", 401), "auth-rejected"),
    ("anthropic", "perm", _anthropic("permission_error", 403), "auth-rejected"),
    ("anthropic", "model", _anthropic("not_found_error", 404), "model-not-found"),
    ("anthropic", "rate", _anthropic("rate_limit_error", 429), "rate-limited"),
    ("anthropic", "busy", _anthropic("overloaded_error", 529), "provider-unavailable"),
    ("anthropic", "api", _anthropic("api_error", 500), "provider-unavailable"),
    ("anthropic", "timeout", _anthropic("timeout_error", 504), "provider-unavailable"),
    ("anthropic", "billing", _anthropic("billing_error", 402), "billing"),
    (
        "anthropic",
        "credit",
        _anthropic("invalid_request_error", 400, "Your credit balance is too low"),
        "billing",
    ),
    # A mid-stream error keeps the 200 of the response that carried it.
    (
        "anthropic",
        "busy-200",
        _anthropic("overloaded_error", 200),
        "provider-unavailable",
    ),
    (
        "anthropic",
        "body-only",
        _ProviderError(status_code=200, body={"error": {"type": "rate_limit_error"}}),
        "rate-limited",
    ),
    ("anthropic", "bad-request", _anthropic("invalid_request_error", 400), None),
    ("anthropic", "new-type-200", _anthropic("something_new", 200), None),
    # OpenAI: the error code or type, before the status.
    ("openai", "quota", _openai(429, code="insufficient_quota"), "billing"),
    ("openai", "quota-type", _openai(429, kind="insufficient_quota"), "billing"),
    ("openai", "key", _openai(401, code="invalid_api_key"), "auth-rejected"),
    ("openai", "model", _openai(404, code="model_not_found"), "model-not-found"),
    ("openai", "rate", _openai(429, code="rate_limit_exceeded"), "rate-limited"),
    ("openai", "stream", _openai(None, code="rate_limit_exceeded"), "rate-limited"),
    ("openai", "server", _openai(None, kind="server_error"), "provider-unavailable"),
    ("openai", "unknown", _openai(400, code="brand_new_code"), None),
    # Gemini: the status name beside the numeric code.
    ("gemini", "auth", _gemini(401, "UNAUTHENTICATED"), "auth-rejected"),
    ("gemini", "perm", _gemini(403, "PERMISSION_DENIED"), "auth-rejected"),
    (
        "gemini",
        "key",
        _gemini(400, "INVALID_ARGUMENT", "API key not valid."),
        "auth-rejected",
    ),
    ("gemini", "model", _gemini(404, "NOT_FOUND"), "model-not-found"),
    ("gemini", "rate", _gemini(429, "RESOURCE_EXHAUSTED"), "rate-limited"),
    ("gemini", "busy", _gemini(503, "UNAVAILABLE"), "provider-unavailable"),
    ("gemini", "internal", _gemini(500, "INTERNAL"), "provider-unavailable"),
    ("gemini", "slow", _gemini(504, "DEADLINE_EXCEEDED"), "provider-unavailable"),
    ("gemini", "bad-request", _gemini(400, "INVALID_ARGUMENT"), None),
    # The status alone, when the provider names no type.
    ("openai", "s401", _openai(401), "auth-rejected"),
    # A bare 403 or 404 says too little: only a named error is a cause.
    ("openai", "s403", _openai(403), None),
    ("openai", "s402", _openai(402), "billing"),
    ("openai", "s404", _openai(404), None),
    (
        "openai",
        "moderation-403",
        _ProviderError(
            status_code=403, code=403, body={"code": 403, "message": "flagged"}
        ),
        None,
    ),
    (
        "openai",
        "plain-404",
        _ProviderError("404 page not found", status_code=404, body="not found"),
        None,
    ),
    # "api_error" is also a catch-all name, so a 4xx status says more.
    ("openai", "catch-all-401", _openai(401, kind="api_error"), "auth-rejected"),
    ("openai", "catch-all-400", _openai(400, kind="api_error"), None),
    ("openai", "s429", _openai(429), "rate-limited"),
    ("openai", "s500", _openai(500), "provider-unavailable"),
    ("openai", "s529", _openai(529), "provider-unavailable"),
    ("gemini", "s503", _ProviderError(code=503), "provider-unavailable"),
    # No answer at all.
    ("anthropic", "sdk-conn", APIConnectionError(_MARKER), "connection-failed"),
    ("openai", "sdk-timeout", _APITimeoutError(_MARKER), "connection-failed"),
    ("gemini", "httpx", httpx.ConnectError(_MARKER), "connection-failed"),
    ("anthropic", "httpx-mid", httpx.ReadError(_MARKER), "connection-failed"),
    ("gemini", "builtin", ConnectionResetError(_MARKER), "connection-failed"),
    ("openai", "builtin-timeout", TimeoutError(_MARKER), "connection-failed"),
    ("openai", "caused", _wrapped(httpx.ConnectTimeout(_MARKER)), "connection-failed"),
    # Unrecognized: no cause, never a guess.
    ("openai", "plain", _ProviderError("connection timeout 401 quota"), None),
]


def _request() -> ModelRequest:
    return ModelRequest(context=[Message(role="user", blocks=[TextBlock(text="hi")])])


async def _run(model: ModelBoundary) -> tuple[dict[str, Any], EventCollector]:
    collector = EventCollector()
    await LoopPlaneHost(RuntimeConfig(model=model)).run("hi", collector)
    return collector.events[-1].payload.model_dump(), collector


@pytest.mark.parametrize(
    ("provider", "error", "cause"),
    [pytest.param(p, e, c, id=f"{p}-{i}") for p, i, e, c in _CASES],
)
async def test_a_failed_request_ends_the_run_with_its_cause(
    provider: str, error: Exception, cause: str | None
) -> None:
    model, _ = make_failing_model(provider, error)

    ending, collector = await _run(model)

    assert ending["reason"] == "unrecoverable-error"
    assert ending.get("cause") == cause
    for event in collector.events:
        assert _MARKER not in event.model_dump_json()


@pytest.mark.parametrize(
    ("provider", "error", "cause"),
    [
        ("anthropic", _anthropic("overloaded_error", 200), "provider-unavailable"),
        ("openai", _openai(None, code="rate_limit_exceeded"), "rate-limited"),
        ("gemini", _gemini(503, "UNAVAILABLE"), "provider-unavailable"),
    ],
)
async def test_an_error_in_mid_stream_is_classified(
    provider: str, error: Exception, cause: str
) -> None:
    model: ModelBoundary
    if provider == "anthropic":
        events = _anthropic_events(("text", "partial"))[:3]
        model = _model(provider, [*events, error])
    elif provider == "openai":
        model = _model(provider, [*_openai_chunks(("text", "partial"))[:1], error])
    else:
        model = _model(provider, [*_gemini_chunks(("text", "partial")), error])

    ending, collector = await _run(model)

    assert "assistant-output-increment" in collector.types
    assert ending.get("cause") == cause


async def test_the_adapter_message_carries_no_provider_text() -> None:
    model, _ = make_failing_model("openai", _openai(429, code="insufficient_quota"))

    with pytest.raises(ModelProviderError) as caught:
        async for _increment in model.stream_turn(_request()):
            pass

    assert getattr(caught.value, "cause", None) == "billing"
    assert _MARKER not in str(caught.value)


@pytest.mark.parametrize(
    "error",
    [
        _gemini(429, "RESOURCE_EXHAUSTED"),
        _gemini(
            429,
            "RESOURCE_EXHAUSTED",
            "resource_exhausted: input token count exceeded the quota",
        ),
    ],
)
async def test_a_gemini_rate_limit_is_not_an_overflow(error: Exception) -> None:
    model, client = make_failing_model("gemini", error)

    with pytest.raises(Exception) as caught:  # noqa: PT011 - the type is the claim
        async for _increment in model.stream_turn(_request()):
            pass

    assert not isinstance(caught.value, ContextOverflowError)
    assert len(client.calls) == 1


def _model(provider: str, events: list[Any]) -> ModelBoundary:
    from loopplane.adapters.anthropic import AnthropicConfig, AnthropicModel
    from loopplane.adapters.gemini import GeminiConfig, GeminiModel
    from loopplane.adapters.openai import OpenAIConfig, OpenAIModel

    if provider == "anthropic":
        return AnthropicModel(
            AnthropicConfig(model="stub", client=AnthropicStubClient([events]))
        )
    if provider == "gemini":
        return GeminiModel(
            GeminiConfig(model="stub", client=GeminiStubClient([events]))
        )
    return OpenAIModel(OpenAIConfig(model="stub", client=OpenAIStubClient([events])))


def _finished(provider: str, stop: str) -> list[Any]:
    """A one-text turn that ends with the provider's own ``stop`` word."""
    if provider == "anthropic":
        events = _anthropic_events(("text", "some words"))
        events[-2] = ns(
            type="message_delta",
            delta=ns(stop_reason=stop),
            usage=ns(output_tokens=7),
        )
        return events
    if provider == "openai":
        chunks = _openai_chunks(("text", "some words"))
        chunks[1] = ns(
            usage=None,
            choices=[ns(delta=ns(content=None, tool_calls=None), finish_reason=stop)],
        )
        return chunks
    chunks = _gemini_chunks(("text", "some words"))
    chunks[0].candidates[0].finish_reason = stop
    return chunks


@pytest.mark.parametrize(
    ("provider", "stop", "cause"),
    [
        ("anthropic", "max_tokens", "output-limit"),
        ("anthropic", "model_context_window_exceeded", "context-too-long"),
        ("anthropic", "refusal", "declined"),
        ("anthropic", "end_turn", None),
        ("openai", "length", "output-limit"),
        ("openai", "content_filter", "declined"),
        ("openai", "stop", None),
        ("gemini", "FinishReason.MAX_TOKENS", "output-limit"),
        ("gemini", "MAX_TOKENS", "output-limit"),
        ("gemini", "FinishReason.SAFETY", "declined"),
        ("gemini", "RECITATION", "declined"),
        ("gemini", "BLOCKLIST", "declined"),
        ("gemini", "PROHIBITED_CONTENT", "declined"),
        ("gemini", "SPII", "declined"),
        ("gemini", "FinishReason.STOP", None),
    ],
)
async def test_how_the_last_reply_finished_is_the_cause(
    provider: str, stop: str, cause: str | None
) -> None:
    ending, collector = await _run(_model(provider, _finished(provider, stop)))

    assert ending["reason"] == "natural-completion"
    assert ending.get("cause") == cause
    turn = next(e for e in collector.events if e.type == "turn-completed")
    assert turn.payload.stop_reason == stop


async def test_a_gemini_prompt_blocked_without_candidates_is_declined() -> None:
    blocked = ns(
        candidates=None,
        prompt_feedback=ns(block_reason="BlockedReason.SAFETY"),
        usage_metadata=None,
    )

    ending, _ = await _run(_model("gemini", [blocked]))

    assert ending["reason"] == "natural-completion"
    assert ending.get("cause") == "declined"


async def test_a_complete_turn_serializes_without_a_finish_field() -> None:
    model = _model("openai", _finished("openai", "stop"))

    increments = [i async for i in model.stream_turn(_request())]

    end = increments[-1]
    assert isinstance(end, TurnEnd)
    assert "finish" not in end.model_dump()
