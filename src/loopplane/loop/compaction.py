"""History compaction (FR-008; research A6): older history compacts into a
mechanically produced summary marker — turn counts, tool names used, bounded
excerpts of the earliest user intents — without ever separating a tool call
from its result.
"""

from __future__ import annotations

from datetime import UTC, datetime

from loopplane.loop.history import HistoryEntry, SessionHistory, is_tool_results_entry
from loopplane.model.content import (
    SummaryDigest,
    SummaryMarkerBlock,
    TextBlock,
    ToolCallBlock,
)

_EXCERPT_CHARS = 80
_EXCERPT_COUNT = 3
DEFAULT_KEEP_LAST = 4
# Marks the excerpt a summary model wrote, always the first one. A digest saved
# before issue #40 has no mark, and its summary counts as an ordinary excerpt.
MODEL_SUMMARY_PREFIX = "[model summary] "


def split_model_summary(excerpts: list[str]) -> tuple[list[str], list[str]]:
    """A digest's excerpts as (the model's summary, if any; the mechanical ones)."""
    count = int(bool(excerpts) and excerpts[0].startswith(MODEL_SUMMARY_PREFIX))
    return excerpts[:count], excerpts[count:]


def _digest(entries: tuple[HistoryEntry, ...]) -> SummaryDigest:
    # A prior summary marker inside the span (a second compaction) is folded in:
    # its turns and tool names add up, and its excerpts come first (earliest).
    # A model's summary in it is carried beside them, so it takes no excerpt slot.
    prior = [
        block.digest
        for entry in entries
        for block in entry.blocks
        if isinstance(block, SummaryMarkerBlock)
    ]
    tool_names = sorted(
        {
            block.tool_name
            for entry in entries
            for block in entry.blocks
            if isinstance(block, ToolCallBlock)
        }
        | {name for digest in prior for name in digest.tool_names}
    )
    summary: list[str] = []
    excerpts: list[str] = []
    for entry in entries:
        if len(excerpts) >= _EXCERPT_COUNT:
            break
        for block in entry.blocks:
            if isinstance(block, SummaryMarkerBlock):
                earlier, mechanical = split_model_summary(block.digest.excerpts)
                summary = earlier or summary
                excerpts.extend(mechanical)
        del excerpts[_EXCERPT_COUNT:]
        if len(excerpts) >= _EXCERPT_COUNT:
            break
        if entry.role != "user" or is_tool_results_entry(entry):
            continue
        text = "".join(
            block.text for block in entry.blocks if isinstance(block, TextBlock)
        )
        if text:
            excerpts.append(text[:_EXCERPT_CHARS])
    return SummaryDigest(
        turn_count=sum(1 for entry in entries if entry.role == "assistant")
        + sum(digest.turn_count for digest in prior),
        tool_names=tool_names,
        excerpts=[*summary, *excerpts],
    )


def _is_marker_entry(entry: HistoryEntry) -> bool:
    return all(isinstance(block, SummaryMarkerBlock) for block in entry.blocks)


def _current_request(entries: tuple[HistoryEntry, ...]) -> HistoryEntry | None:
    """The newest message a person wrote: what the run is working on."""
    for entry in reversed(entries):
        if (
            entry.role == "user"
            and not is_tool_results_entry(entry)
            and not _is_marker_entry(entry)
        ):
            return entry
    return None


def compact_history(
    history: SessionHistory, *, keep_last: int = DEFAULT_KEEP_LAST
) -> bool:
    """Compact everything but the most recent entries into one summary
    marker. The cut point moves earlier as needed so a tool call and its
    result always stay on the same side. The newest message a person wrote stays
    word for word, right after the marker: a long run would otherwise lose its
    own task among its tool results. Returns False when there is nothing
    worth compacting, which includes an earlier marker standing alone before the
    kept entries: replacing it by itself would free nothing.
    """
    entries = history.snapshot()
    if len(entries) < 2:
        return False
    # Keep at most `keep_last` entries, but always compact at least the first
    # entry when there is more than one — so a short history of few but large
    # entries can still free space on the overflow retry (FR-008).
    keep_from = max(1, min(len(entries) - keep_last, len(entries) - 1))
    # Never cut between a tool call and its result.
    while keep_from > 0 and is_tool_results_entry(entries[keep_from]):
        keep_from -= 1
    if keep_from <= 0:
        return False
    current = _current_request(entries)
    stays = [entry for entry in entries[:keep_from] if entry is current]
    dropped = tuple(entry for entry in entries[:keep_from] if entry is not current)
    if all(_is_marker_entry(entry) for entry in dropped):
        return False
    marker = HistoryEntry(
        role="user",
        blocks=(SummaryMarkerBlock(digest=_digest(dropped)),),
        recorded_at=datetime.now(UTC),
    )
    history.replace_prefix(keep_from, marker, *stays)
    return True
