"""A failure injected mid-write must leave the previous file content readable
(file USD ledger, file replay store compaction, memory store), and the success
path must keep writing the same bytes.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from loopplane.ledger.file import FileUsdLedger
from loopplane.memory.store import MemoryEntry, MemoryStore
from loopplane.webapi import replay as replay_module
from loopplane.webapi.replay import EventReplayRecord, FileEventReplayStore

pytestmark = pytest.mark.anyio

_T = datetime(2026, 1, 1, tzinfo=UTC)


class _MidWriteFailure(RuntimeError):
    pass


def _leftovers(directory: Path, keep: set[str]) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name not in keep)


# --- file USD ledger -----------------------------------------------------------


async def test_ledger_failed_write_keeps_the_previous_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = FileUsdLedger(tmp_path)
    await ledger.add("alice", "2026-01", Decimal("1.5"))
    (target,) = tmp_path.iterdir()

    real_dump = json.dump

    def failing_dump(obj: Any, handle: Any, **kwargs: Any) -> None:
        handle.write('{"principal_id": "al')  # a partial write, then the crash
        raise _MidWriteFailure

    monkeypatch.setattr(json, "dump", failing_dump)
    with pytest.raises(_MidWriteFailure):
        await ledger.add("alice", "2026-01", Decimal("2"))
    monkeypatch.setattr(json, "dump", real_dump)

    assert ledger.get("alice", "2026-01") == Decimal("1.5")
    assert _leftovers(tmp_path, {target.name}) == []


async def test_ledger_success_path_bytes_are_unchanged(tmp_path: Path) -> None:
    ledger = FileUsdLedger(tmp_path)
    await ledger.add("alice", "2026-01", Decimal("1.5"))
    (target,) = tmp_path.iterdir()
    assert target.read_bytes() == (
        b'{"principal_id": "alice", "month": "2026-01", "usd_total": "1.5"}'
    )


# --- file replay store compaction ----------------------------------------------


def _record(sequence: int) -> EventReplayRecord:
    return EventReplayRecord(
        session_id="s1",
        sequence=sequence,
        principal_id="p1",
        frame=f"id: {sequence}\ndata: x\n\n",
        recorded_at=_T,
    )


async def test_replay_compaction_failure_keeps_the_previous_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FileEventReplayStore(tmp_path, max_events_per_session=10)
    await store.append(_record(1))
    await store.append(_record(2))
    record_file = tmp_path / "s1" / "event-replay.jsonl"
    before = record_file.read_bytes()

    real_encode = replay_module._encode
    calls = 0

    def failing_encode(record: EventReplayRecord) -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise _MidWriteFailure
        return real_encode(record)

    monkeypatch.setattr(replay_module, "_encode", failing_encode)
    with pytest.raises(_MidWriteFailure):
        store._compact("s1")
    monkeypatch.setattr(replay_module, "_encode", real_encode)

    records, problems = store.load_after("s1", "p1", 0, limit=10)
    assert [r.sequence for r in records] == [1, 2]
    assert problems == []
    assert record_file.read_bytes() == before
    assert _leftovers(record_file.parent, {record_file.name}) == []


async def test_replay_compaction_success_bytes_are_unchanged(tmp_path: Path) -> None:
    store = FileEventReplayStore(tmp_path, max_events_per_session=2)
    for sequence in (1, 2, 3):
        await store.append(_record(sequence))
    record_file = tmp_path / "s1" / "event-replay.jsonl"
    expected = "".join(
        replay_module._encode(_record(sequence)) + "\n" for sequence in (2, 3)
    )
    assert record_file.read_bytes() == expected.encode("utf-8")


# --- memory store ---------------------------------------------------------------


class _CrashingHandle:
    """Wraps a real text handle: the first write lands partially, then the process
    'crashes' (raises)."""

    def __init__(self, real: Any) -> None:
        self._real = real

    def __enter__(self) -> _CrashingHandle:
        self._real.__enter__()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._real.__exit__(*exc_info)

    def write(self, data: str) -> int:
        self._real.write(data[:5])
        self._real.flush()
        raise _MidWriteFailure

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def test_memory_failed_write_keeps_the_previous_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MemoryStore(tmp_path)
    store.write(MemoryEntry(name="n", description="old", body="old body"))
    (target,) = tmp_path.iterdir()

    real_open = Path.open

    def crashing_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        return _CrashingHandle(real_open(self, *args, **kwargs))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", crashing_open)
        with pytest.raises(_MidWriteFailure):
            store.write(MemoryEntry(name="n", description="new", body="new body"))

    entry = store.get("n")
    assert entry is not None and entry.description == "old"
    assert _leftovers(tmp_path, {target.name}) == []


def test_memory_success_path_bytes_are_unchanged(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path)
    entry = MemoryEntry(name="n", description="d", body="b")
    store.write(entry)
    (target,) = tmp_path.iterdir()
    assert target.read_bytes() == entry.model_dump_json().encode("utf-8")
