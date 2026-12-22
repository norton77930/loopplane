"""Shared model-provider adapter error and a public-safe error-text helper (020).

A provider or transport fault raised by a model-provider adapter. Its message is
public-safe: it carries no credential and no raw response body — only a short summary.
The Agent Loop terminates the run as ``unrecoverable-error`` and emits no raw text;
only the ``cause`` code crosses the event bus (ADR 0026).
"""

from __future__ import annotations

from loopplane.model.boundary import ModelFailure, ModelFailureCause


class ModelProviderError(ModelFailure):
    """A provider/transport fault with a public-safe message."""


# The names the providers give their errors (Anthropic types, OpenAI codes and
# types, Gemini statuses); no two providers use one name for different things.
_CAUSE_BY_NAME: dict[str, ModelFailureCause] = {
    "authentication_error": "auth-rejected",
    "permission_error": "auth-rejected",
    "not_found_error": "model-not-found",
    "rate_limit_error": "rate-limited",
    "overloaded_error": "provider-unavailable",
    "api_error": "provider-unavailable",
    "timeout_error": "provider-unavailable",
    "billing_error": "billing",
    "insufficient_quota": "billing",
    "invalid_api_key": "auth-rejected",
    "model_not_found": "model-not-found",
    "rate_limit_exceeded": "rate-limited",
    "server_error": "provider-unavailable",
    "UNAUTHENTICATED": "auth-rejected",
    "PERMISSION_DENIED": "auth-rejected",
    "NOT_FOUND": "model-not-found",
    "RESOURCE_EXHAUSTED": "rate-limited",
    "UNAVAILABLE": "provider-unavailable",
    "INTERNAL": "provider-unavailable",
    "DEADLINE_EXCEEDED": "provider-unavailable",
}

# No 403 or 404: a moderation refusal and a wrong base URL answer with those too,
# so only a named error makes a cause of them.
_CAUSE_BY_STATUS: dict[int, ModelFailureCause] = {
    401: "auth-rejected",
    402: "billing",
    429: "rate-limited",
}


def classify_error(exc: BaseException) -> ModelFailureCause | None:
    """Why a provider call failed, or ``None`` when that is not recognized.

    Read by duck-typing, so no SDK is imported. The provider's own error name
    comes first, because an error in the middle of a stream arrives with status
    200; the HTTP status second; a connection or timeout class when there is no
    status. Message text is read only where the provider names nothing narrower.
    ``api_error`` is also a catch-all name (Ollama's compatible API gives it to
    any status it has no name for), so beside a 4xx status the status decides.
    """

    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = getattr(exc, "code", None)
    if not isinstance(status, int):
        status = None
    client_status = status is not None and 400 <= status < 500

    body = getattr(exc, "body", None)
    detail = body.get("error", body) if isinstance(body, dict) else None
    if not isinstance(detail, dict):
        detail = {}
    names = (
        getattr(exc, "code", None),
        getattr(exc, "type", None),
        detail.get("code"),
        detail.get("type"),
        getattr(exc, "status", None),
    )
    for name in names:
        if name == "api_error" and client_status:
            continue
        if isinstance(name, str) and name in _CAUSE_BY_NAME:
            return _CAUSE_BY_NAME[name]
    if "invalid_request_error" in names and "credit balance" in _lowered(exc):
        return "billing"
    if "INVALID_ARGUMENT" in names and "api key not valid" in _lowered(exc):
        return "auth-rejected"

    if status is not None:
        if status >= 500:
            return "provider-unavailable"
        return _CAUSE_BY_STATUS.get(status)

    if _is_connection_error(exc) or _is_connection_error(exc.__cause__):
        return "connection-failed"
    return None


def _lowered(exc: BaseException) -> str:
    return error_text(exc).lower()


def _is_connection_error(exc: BaseException | None) -> bool:
    if exc is None:
        return False
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    return any(
        kind.__name__ == "APIConnectionError"
        or (kind.__name__ == "TransportError" and kind.__module__.startswith("httpx"))
        for kind in type(exc).__mro__
    )


def error_text(exc: BaseException) -> str:
    """A best-effort, read-only summary of a provider exception for matching only.

    Never placed in a caller-visible message; used solely to classify an error (e.g.
    to detect a context-overflow signal).
    """

    message = getattr(exc, "message", None)
    if isinstance(message, str):
        return message
    return str(exc)
