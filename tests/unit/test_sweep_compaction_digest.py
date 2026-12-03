"""A second compaction folds the earlier summary marker into the new one."""

from __future__ import annotations

import pytest

from loopplane.loop.compaction import compact_history
from loopplane.loop.history import SessionHistory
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
