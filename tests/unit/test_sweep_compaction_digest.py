"""A second compaction folds the earlier summary marker into the new one."""

from __future__ import annotations

import pytest

from loopplane.loop.compaction import MODEL_SUMMARY_PREFIX, compact_history
from loopplane.loop.history import HistoryEntry, SessionHistory
from loopplane.model.content import (
    SummaryDigest,
    SummaryMarkerBlock,
    TextBlock,
    ToolCallBlock,
)

pytestmark = pytest.mark.anyio


def _call(name: str) -> ToolCallBlock:
    return ToolCallBlock(call_id=f"call-{name}", tool_name=name, input={})


def _marker(history: SessionHistory) -> SummaryMarkerBlock:
    [block] = history.snapshot()[0].blocks
    assert isinstance(block, SummaryMarkerBlock)
    return block


async def _first_compaction() -> SessionHistory:
    history = SessionHistory()
    await history.append("user", [TextBlock(text="alpha")])
    await history.append("assistant", [_call("read")])
    await history.append("user", [TextBlock(text="beta")])
    await history.append("assistant", [_call("grep")])
    await history.append("user", [TextBlock(text="gamma")])
    await history.append("assistant", [TextBlock(text="x")])
    assert compact_history(history, keep_last=2)
    return history


async def test_first_compaction_digest_is_unchanged() -> None:
    history = await _first_compaction()

    expected = SummaryMarkerBlock(
        digest=SummaryDigest(
            turn_count=2, tool_names=["grep", "read"], excerpts=["alpha", "beta"]
        )
    )
    assert _marker(history).model_dump_json() == expected.model_dump_json()


async def test_second_compaction_folds_the_first_marker() -> None:
    history = await _first_compaction()
    await history.append("user", [TextBlock(text="delta")])
    await history.append("assistant", [_call("edit")])
    await history.append("user", [TextBlock(text="epsilon")])
    await history.append("assistant", [TextBlock(text="y")])

    assert compact_history(history, keep_last=2)

    assert _marker(history).digest == SummaryDigest(
        turn_count=4,
        tool_names=["edit", "grep", "read"],
        excerpts=["alpha", "beta", "gamma"],
    )


def _with_excerpts(history: SessionHistory, excerpts: list[str]) -> None:
    [entry, *_] = history.snapshot()
    digest = SummaryDigest(turn_count=2, tool_names=["read"], excerpts=excerpts)
    history.replace_entry(
        0,
        HistoryEntry(
            role="user",
            blocks=(SummaryMarkerBlock(digest=digest),),
            recorded_at=entry.recorded_at,
        ),
    )


async def _second_compaction(earlier: list[str]) -> list[str]:
    history = await _first_compaction()
    _with_excerpts(history, earlier)
    await history.append("user", [TextBlock(text="delta")])
    await history.append("assistant", [TextBlock(text="y")])
    assert compact_history(history, keep_last=2)
    return _marker(history).digest.excerpts


async def test_an_earlier_model_summary_takes_no_excerpt_slot() -> None:
    summary = MODEL_SUMMARY_PREFIX + "what happened"

    # The summary stays first, and all three excerpts still fit beside it.
    assert await _second_compaction([summary, "alpha", "beta"]) == [
        summary,
        "alpha",
        "beta",
        "gamma",
    ]


async def test_a_summary_saved_without_the_prefix_is_kept_as_an_excerpt() -> None:
    assert await _second_compaction(["an old model summary"]) == [
        "an old model summary",
        "gamma",
    ]


async def test_an_earlier_marker_alone_is_not_compacted_again() -> None:
    history = await _first_compaction()
    before = history.snapshot()
    assert len(before) == 3

    assert not compact_history(history, keep_last=2)
    assert not compact_history(history, keep_last=4)
    assert history.snapshot() == before


async def test_a_marker_and_the_newest_message_are_not_compacted_again() -> None:
    history = SessionHistory()
    await history.append("user", [TextBlock(text="alpha")])
    await history.append("user", [TextBlock(text="the task")])
    for name in ("read", "grep"):
        await history.append("assistant", [_call(name)])
    assert compact_history(history, keep_last=2)
    before = history.snapshot()
    assert len(before) == 4  # marker, the task, two calls

    assert not compact_history(history, keep_last=2)
    assert history.snapshot() == before


async def test_a_history_without_a_persons_message_is_compacted_as_before() -> None:
    history = SessionHistory()
    for name in ("read", "grep", "edit"):
        await history.append("assistant", [_call(name)])

    assert compact_history(history, keep_last=1)

    assert _marker(history).digest.tool_names == ["grep", "read"]
    assert len(history.snapshot()) == 2
