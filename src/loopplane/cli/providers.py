"""Model provider selection for the CLI (spec FR-005, FR-006; research R4).

Credential-free by default: a stateless ``DemoModel`` that emits one canned
response per turn, never exhausts, and never touches the network. A real model is
opt-in via ``LOOPPLANE_MODEL="module:function"`` naming an importable
``ModelBoundary`` builder. A reference that cannot be built is an error, never the
demo: the person asked for a particular model, so answering with a canned one would
let them believe they are talking to their provider. The error names the reference
and the reason class only — never the builder's own error text, which may carry a
credential.
"""

from __future__ import annotations

import importlib
from collections.abc import AsyncIterator, Mapping

from loopplane.model import (
    ModelBoundary,
    ModelIncrement,
    ModelRequest,
    TextIncrement,
    TokenUsage,
    TurnEnd,
)

DEMO_RESPONSE = (
    "LoopPlane demo model: no provider is configured, so this is a canned offline "
    "response. Set LOOPPLANE_MODEL to a 'module:function' ModelBoundary builder to "
    "use a real model."
)


class DemoModel:
    """A stateless, credential-free model: one canned text turn per request."""

    def __init__(self, response: str = DEMO_RESPONSE) -> None:
        self._response = response

    def context_capacity(self) -> int:
        return 1_000_000

    async def stream_turn(self, request: ModelRequest) -> AsyncIterator[ModelIncrement]:
        yield TextIncrement(text=self._response)
        yield TurnEnd(stop_reason="end-turn", usage=TokenUsage())


class ModelConfigurationError(Exception):
    """``LOOPPLANE_MODEL`` is set but no model can be built from it.

    ``str()`` is safe to print: it carries the reference the person typed and a fixed
    reason, never anything the builder raised.
    """

    def __init__(self, reference: str, reason: str) -> None:
        super().__init__(
            f"cannot use LOOPPLANE_MODEL={reference!r}: {reason}. "
            "LoopPlane did not start, and will not answer with the demo model "
            "instead. Set LOOPPLANE_MODEL to 'module:function' naming an importable "
            "builder that returns a ModelBoundary, or unset it to use the demo model."
        )
        self.reference = reference
        self.reason = reason


def select_model(env: Mapping[str, str]) -> ModelBoundary:
    """The demo model when no model is named; the named model, or an error.

    Raises:
        ModelConfigurationError: ``LOOPPLANE_MODEL`` is set (not blank) but cannot be
            built into a ``ModelBoundary``.
    """
    reference = (env.get("LOOPPLANE_MODEL") or "").strip()
    if not reference:
        return DemoModel()
    module_name, separator, attr = reference.partition(":")
    if not separator or not module_name or not attr:
        raise ModelConfigurationError(
            reference, "it is not in 'module:function' form (a model id is not enough)"
        )
    try:
        module = importlib.import_module(module_name)
    except Exception:
        raise ModelConfigurationError(
            reference, f"module {module_name!r} could not be imported"
        ) from None
    builder = getattr(module, attr, None)
    if not callable(builder):
        raise ModelConfigurationError(
            reference, f"module {module_name!r} has no callable {attr!r}"
        )
    try:
        model = builder()
    except Exception:
        # Deliberately not chained or described: the builder's message may hold a key.
        raise ModelConfigurationError(
            reference, "the builder raised an error while creating the model"
        ) from None
    if not isinstance(model, ModelBoundary):
        raise ModelConfigurationError(
            reference, "the builder did not return a ModelBoundary"
        )
    return model
