"""A message may hold a character that ``str.splitlines`` takes for the end of a line
(U+2028, U+2029, U+0085). JSON leaves these as they are, so a reader of JSON lines or of
SSE frames that splits on them cuts a record in two and loses it.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loopplane.checkpoint import FileCheckpointStore, SessionMetaRecord, UserInputRecord
from loopplane.checkpoint.rebuild import rebuild_session
from loopplane.events import serialize_event
from loopplane.events.envelope import (
    AssistantOutputIncrementEvent,
    AssistantOutputIncrementPayload,
)
from loopplane.host.messages import (
    MessageText,
    checkpoint_records_to_session_messages,
)
from loopplane.model.content import TextBlock
from loopplane.webapi.live import replay_event_messages

pytestmark = pytest.mark.anyio

_T = datetime(2026, 1, 1, tzinfo=UTC)
_SEPARATORS = pytest.mark.parametrize(
    "separator", ["\u2028", "\u2029", "\u0085"], ids=["U+2028", "U+2029", "U+0085"]
)


def _user(sequence: int, text: str) -> UserInputRecord:
    return UserInputRecord(
        session_id="s1",
        sequence=sequence,
        recorded_at=_T,
        payload={"blocks": [TextBlock(text=text)]},
    )


def _texts(messages: Iterable[Iterable[object]]) -> list[str]:
    return [
        block.text
        for blocks in messages
        for block in blocks
        if isinstance(block, TextBlock | MessageText)
    ]


@_SEPARATORS
async def test_a_stored_message_with_a_line_separator_is_read_back(
    tmp_path: Path, separator: str
) -> None:
    store = FileCheckpointStore(tmp_path)
    written = [_user(1, f"before{separator}after"), _user(2, "next")]
    for record in written:
        await store.append(record)

    records, problems = store.load("s1")

    assert problems == []
    assert records == written


@_SEPARATORS
async def test_a_title_with_a_line_separator_is_in_the_list(
    tmp_path: Path, separator: str
) -> None:
    store = FileCheckpointStore(tmp_path)
    title = f"before{separator}after"
    await store.append(
        SessionMetaRecord(
            session_id="s1",
            sequence=1,
            recorded_at=_T,
            payload={"created_at": _T, "label": "old"},
        )
    )
    await store.set_title("s1", title)

    assert [summary.label for summary in store.list_sessions()] == [title]


async def test_a_message_an_older_version_skipped_comes_back_in_its_place(
    tmp_path: Path,
) -> None:
    # The older version did not read the first message, so it gave its number again.
    store = FileCheckpointStore(tmp_path)
    for record in (_user(1, "one\u2028two"), _user(1, "three"), _user(2, "four")):
        await store.append(record)

    records, problems = store.load("s1")

    texts = ["one\u2028two", "three", "four"]
    assert problems == []
    assert _texts(entry.blocks for entry in rebuild_session(records).entries) == texts
    items = checkpoint_records_to_session_messages(records)
    assert _texts(item.blocks for item in items if hasattr(item, "blocks")) == texts


async def test_a_corrupt_line_is_reported_with_its_number_in_the_file(
    tmp_path: Path,
) -> None:
    store = FileCheckpointStore(tmp_path)
    await store.append(_user(1, "one\u2028two\u2028three"))
    (path,) = tmp_path.rglob("*.jsonl")
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("{not json\n")

    records, problems = store.load("s1")

    assert len(records) == 1
    assert problems == ["skipped a corrupt checkpoint record at line 2"]


@_SEPARATORS
def test_a_live_channel_replays_an_event_with_a_line_separator(separator: str) -> None:
    text = f"before{separator}after"
    event = AssistantOutputIncrementEvent(
        session_id="s1",
        sequence=4,
        occurred_at=_T,
        payload=AssistantOutputIncrementPayload(text=text, turn_index=0),
    )
    frame = f"id: 4\ndata: {serialize_event(event)}\n\n"

    (message,) = replay_event_messages(deque([(4, frame)]), 0)

    payload = message["payload"]
    assert isinstance(payload, dict)
    assert payload["payload"]["text"] == text
