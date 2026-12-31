"""The optional cheap-model compaction summarizer (spec 042): a FAIL-SAFE async
overlay on the mechanical digest.

Compaction (``compact_history``) always runs first and produces a complete,
valid ``SummaryMarkerBlock``. When a host supplies a summarizer ``ModelBoundary``,
this overlay *tries* to put a model-written summary of the dropped conversation
span before the mechanical excerpts. The single non-negotiable property is
**FAIL-SAFE**: ANY failure — an exception (including ``ContextOverflowError``), a
timeout, or empty output — falls back to the unchanged mechanical marker. The
overlay never raises for one, so a summarizer can never break a run. What the summary
cost is handed to the caller, outside this guard.

The summarizer is a single, plain model turn: it advertises no tools and uses no
assembler, so it cannot recurse into compaction (FR-007).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import anyio

from loopplane.loop._stream import read_until_stopped
from loopplane.loop.compaction import MODEL_SUMMARY_PREFIX, split_model_summary
from loopplane.loop.history import HistoryEntry
from loopplane.model.boundary import (
    Message,
    ModelBoundary,
    ModelIncrement,
    ModelRequest,
    TextIncrement,
    TokenUsage,
    TurnEnd,
)
from loopplane.model.content import SummaryDigest, SummaryMarkerBlock, TextBlock

# A small guard so a slow/hung summarizer cannot stall a run; a cheap summarizer
# is meant to be fast. On timeout the mechanical digest is kept (FR-005/FR-006).
DEFAULT_SUMMARIZER_TIMEOUT_SECONDS = 30.0

_INSTRUCTION = (
    "Summarize the following conversation so far, preserving the key facts, "
    "decisions, and context needed to continue the work. Be concise."
)


def _summarize_request(dropped: tuple[HistoryEntry, ...]) -> ModelRequest:
    """Build the summarize turn: a concise instruction followed by the dropped
    span, advertising no tools (so the summarizer cannot call tools)."""
    messages: list[Message] = [
        Message(role="user", blocks=[TextBlock(text=_INSTRUCTION)])
    ]
    messages.extend(
        Message(role=entry.role, blocks=list(entry.blocks)) for entry in dropped
    )
    return ModelRequest(context=messages, tools=[])


async def _collect_summary(
    summarizer: ModelBoundary,
    request: ModelRequest,
    cancellation: anyio.Event,
    reported: list[TokenUsage],
) -> str:
    """The summary; empty when the run was stopped before it was complete. What the
    model says it used goes into ``reported``, also when the summary is not used."""
    parts: list[str] = []

    async def keep(increment: ModelIncrement) -> None:
        if isinstance(increment, TextIncrement):
            parts.append(increment.text)
        elif isinstance(increment, TurnEnd):
            reported[:] = [increment.usage]

    await read_until_stopped(summarizer.stream_turn(request), cancellation, keep)
    return "" if cancellation.is_set() else "".join(parts)


async def summarize_compaction(
    *,
    summarizer: ModelBoundary,
    dropped: tuple[HistoryEntry, ...],
    marker: SummaryMarkerBlock,
    timeout_seconds: float | None = None,
    cancellation: anyio.Event | None = None,
    record_usage: Callable[[TokenUsage], Awaitable[None]] | None = None,
) -> SummaryMarkerBlock:
    """Return a marker carrying the MODEL's summary in its digest, or the
    unchanged mechanical ``marker`` on ANY failure (FAIL-SAFE).

    The model summary comes first in the digest's ``excerpts``, in place of an
    earlier one; the excerpts themselves, ``turn_count`` and ``tool_names`` stay
    mechanical. The summarizer turn advertises no tools and
    uses no assembler, so it cannot recurse into compaction. ``timeout_seconds``
    defaults to :data:`DEFAULT_SUMMARIZER_TIMEOUT_SECONDS` (resolved at call time).
    ``cancellation`` is the run's: once it is set, the wait ends and the mechanical
    marker stands. ``record_usage`` gets the usage that the model reported, also when
    its summary cannot be used: it is paid for all the same.
    """
    if timeout_seconds is None:
        timeout_seconds = DEFAULT_SUMMARIZER_TIMEOUT_SECONDS
    request = _summarize_request(dropped)
    reported: list[TokenUsage] = []
    summary = ""
    try:
        with anyio.fail_after(timeout_seconds):
            summary = await _collect_summary(
                summarizer, request, cancellation or anyio.Event(), reported
            )
    except Exception:
        # Any failure — exception, ContextOverflowError, or TimeoutError — keeps
        # the mechanical digest. The overlay must never break a run.
        pass
    if reported and record_usage is not None:
        await record_usage(reported[0])
    if not summary.strip():
        # A failure, or empty / whitespace-only output, which is not a valid summary.
        return marker
    # The dropped span held the earlier summary, so the new one covers it too.
    _, mechanical = split_model_summary(marker.digest.excerpts)
    return SummaryMarkerBlock(
        digest=SummaryDigest(
            turn_count=marker.digest.turn_count,
            tool_names=marker.digest.tool_names,
            excerpts=[MODEL_SUMMARY_PREFIX + summary, *mechanical],
        )
    )
