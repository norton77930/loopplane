"""The SQLite store with one kept connection, and the store without it (ADR 0027)."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import pytest

from loopplane.checkpoint import (
    AssistantMessageRecord,
    CheckpointRecord,
    ReplacementDecisionRecord,
    SessionMetaRecord,
    SqliteCheckpointStore,
    TerminationRecord,
    ToolResultRecord,
    UserInputRecord,
)
from loopplane.checkpoint.sqlite import _another_file_depends_on
from loopplane.host.snapshot import _checkpoint_references
from loopplane.model.content import TextBlock, ToolResultBlock
from tests.sqlite_recording import (
    DOES_NOT_WAIT,
    WAITS,
    SqliteRecording,
    journal_mode_bytes,
    log_of,
    record_sqlite,
)

pytestmark = pytest.mark.anyio

_T0 = datetime(2026, 12, 23, tzinfo=UTC)
_WAL = b"\x02\x02"
_ORDINARY = b"\x01\x01"


def _meta(sequence: int = 1) -> SessionMetaRecord:
    return SessionMetaRecord(
        session_id="s1",
        sequence=sequence,
        recorded_at=_T0,
        payload={"created_at": _T0, "label": "one"},
    )


def _user(sequence: int, text: str = "hello") -> UserInputRecord:
    return UserInputRecord(
        session_id="s1",
        sequence=sequence,
        recorded_at=_T0,
        payload={"blocks": [TextBlock(text=text)]},
    )


def _tool_result(reference: str | None) -> ToolResultRecord:
    block = ToolResultBlock(
        call_id="c1",
        outputs=[TextBlock(text="result")],
        outcome="success",
        artifact_reference=reference,
    )
    return ToolResultRecord(
        session_id="s1", sequence=2, recorded_at=_T0, payload={"block": block}
    )


_ASSISTANT = AssistantMessageRecord(
    session_id="s1",
    sequence=2,
    recorded_at=_T0,
    payload={"blocks": [TextBlock(text="answer")]},
)
_TERMINATION = TerminationRecord(
    session_id="s1",
    sequence=2,
    recorded_at=_T0,
    payload={"reason": "natural-completion", "turns_taken": 1},
)
_REPLACEMENT = ReplacementDecisionRecord(
    session_id="s1",
    sequence=2,
    recorded_at=_T0,
    payload={
        "artifact_reference": "r1",
        "replaced_call_id": "c1",
        "preview": "p",
        "decided_at": _T0,
    },
)


class _Root:
    """A storage check that can be revoked and counts its calls."""

    def __init__(self) -> None:
        self.valid = True
        self.checks = 0

    def __call__(self) -> None:
        self.checks += 1
        if not self.valid:
            raise RuntimeError("storage authority revoked")


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "data" / "checkpoints.sqlite3"


@pytest.fixture
def root() -> _Root:
    return _Root()


@pytest.fixture
def recording(monkeypatch: pytest.MonkeyPatch) -> SqliteRecording:
    return record_sqlite(monkeypatch)


@pytest.fixture
def store(
    database: Path, root: _Root, recording: SqliteRecording
) -> Iterator[SqliteCheckpointStore]:
    store = SqliteCheckpointStore(database, validate_root=root, keep_open=True)
    yield store
    root.valid = True
    store.close()


def _sequences(store: SqliteCheckpointStore) -> list[int]:
    records, problems = store.load("s1")
    assert problems == []
    return [record.sequence for record in records]


async def test_a_store_without_the_mode_runs_the_statements_of_before(
    database: Path, recording: SqliteRecording
) -> None:
    """Pins file, order and count: every other host keeps this behaviour."""

    store = SqliteCheckpointStore(database)
    opening = [
        "CREATE TABLE IF NOT EXISTS records (session_id TEXT NOT NULL, "
        "sequence INTEGER NOT NULL, recorded_at TEXT NOT NULL, data TEXT NOT NULL, "
        "PRIMARY KEY (session_id, sequence))",
        "SELECT type, name, tbl_name, sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name, tbl_name",
        "PRAGMA table_info(records)",
    ]
    insert = (
        "INSERT INTO records(session_id, sequence, recorded_at, data) "
        "VALUES (?, ?, ?, ?)"
    )
    load = "SELECT data FROM records WHERE session_id = ? ORDER BY sequence"
    listing = (
        "SELECT session_id, recorded_at, data FROM records "
        "ORDER BY session_id, sequence"
    )
    delete = "DELETE FROM records WHERE session_id = ?"

    store.initialize()
    await store.append(_meta())
    await store.append(_user(2))
    store.load("s1")
    store.list_sessions()
    await store.set_title("s1", "two")
    store.delete_session("s1")

    assert recording.statements == [
        *opening,
        "COMMIT",
        *opening,
        insert,
        "COMMIT",
        *opening,
        insert,
        "COMMIT",
        *opening,
        load,
        *opening,
        listing,
        *opening,
        load,
        *opening,
        insert,
        "COMMIT",
        *opening,
        delete,
        "COMMIT",
    ]
    assert recording.opened == 8
    assert set(recording.commits) == {WAITS}
    assert journal_mode_bytes(database) == _ORDINARY
    assert [path.name for path in database.parent.iterdir()] == [database.name]


async def test_one_connection_serves_every_operation(
    store: SqliteCheckpointStore, database: Path, recording: SqliteRecording
) -> None:
    await store.append(_meta())
    await store.append(_user(2))
    assert _sequences(store) == [1, 2]
    assert [item.session_id for item in store.list_sessions()] == ["s1"]
    await store.set_title("s1", "two")
    store.delete_session("s1")
    assert store.list_sessions() == []

    assert recording.opened == 1
    assert journal_mode_bytes(database) == _WAL
    assert log_of(database).is_file()


def test_a_missing_database_is_not_created_by_a_read(
    store: SqliteCheckpointStore, database: Path, recording: SqliteRecording
) -> None:
    assert store.load("s1") == ([], [])
    assert store.list_sessions() == []
    store.delete_session("s1")
    assert recording.opened == 0
    assert not database.exists()


@pytest.mark.parametrize(
    ("record", "level"),
    [
        (_meta(2), WAITS),
        (_REPLACEMENT, WAITS),
        (_tool_result("r1"), WAITS),
        (_tool_result(None), DOES_NOT_WAIT),
        (_user(2), DOES_NOT_WAIT),
        (_ASSISTANT, DOES_NOT_WAIT),
        (_TERMINATION, DOES_NOT_WAIT),
    ],
    ids=lambda value: getattr(value, "record_kind", None),
)
async def test_only_a_record_another_file_depends_on_waits(
    store: SqliteCheckpointStore,
    recording: SqliteRecording,
    record: CheckpointRecord,
    level: int,
) -> None:
    # The opposite level before it: neither may stay on the kept connection.
    await store.append(_user(1) if level == WAITS else _meta(1))
    await store.append(record)
    assert recording.commits[-1] == level


_EVERY_KIND = (
    _meta(2),
    _user(2),
    _ASSISTANT,
    _tool_result("r1"),
    _REPLACEMENT,
    _TERMINATION,
)


async def test_every_record_the_checks_match_with_a_stored_result_waits(
    tmp_path: Path,
) -> None:
    kinds = get_args(get_args(CheckpointRecord)[0])
    assert {type(record) for record in _EVERY_KIND} == set(kinds)

    naming_a_result = []
    for index, record in enumerate(_EVERY_KIND):
        database = tmp_path / f"{index}.sqlite3"
        await SqliteCheckpointStore(database).append(record)
        references = _checkpoint_references(database)
        assert references is not None
        if references.call_ids:
            naming_a_result.append(record)

    assert naming_a_result == [_tool_result("r1"), _REPLACEMENT]
    assert all(_another_file_depends_on(record) for record in naming_a_result)


async def test_a_changed_entry_and_a_deletion_wait(
    store: SqliteCheckpointStore, recording: SqliteRecording
) -> None:
    await store.append(_meta())
    for change in (
        store.set_title("s1", "two"),
        store.update_session_metadata("s1", starred=True),
        store.update_session_metadata("s1", context_id="docs"),
    ):
        await store.append(_user(recording.opened * 100 + len(recording.commits)))
        await change
        assert recording.commits[-2:] == [DOES_NOT_WAIT, WAITS]
    await store.append(_user(900))
    store.delete_session("s1")
    assert recording.commits[-2:] == [DOES_NOT_WAIT, WAITS]


@pytest.mark.parametrize("refusal", ["error", "other_mode"])
async def test_a_failed_switch_to_wal_keeps_the_old_mode_and_waits(
    database: Path,
    store: SqliteCheckpointStore,
    recording: SqliteRecording,
    refusal: str,
) -> None:
    """A lock makes the switch fail; a file system without WAL answers "delete"."""

    if refusal == "error":
        recording.failing.add("PRAGMA journal_mode=WAL")
    else:
        recording.answers["PRAGMA journal_mode=WAL"] = "PRAGMA journal_mode=DELETE"

    await store.append(_meta())
    await store.append(_user(2))
    await store.append(_ASSISTANT.model_copy(update={"sequence": 3}))

    assert _sequences(store) == [1, 2, 3]
    assert recording.opened == 1
    assert recording.commits == [WAITS, WAITS, WAITS]
    assert journal_mode_bytes(database) == _ORDINARY
    assert not log_of(database).exists()


def _another_program_can_write(database: Path) -> bool:
    other = sqlite3.connect(database, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()
    return True


@pytest.mark.parametrize("step", ["insert", "commit", "read", "delete"])
async def test_a_failed_operation_leaves_no_trace(
    store: SqliteCheckpointStore,
    database: Path,
    recording: SqliteRecording,
    step: str,
) -> None:
    await store.append(_meta())
    await store.append(_user(2))

    if step == "insert":
        with pytest.raises(sqlite3.IntegrityError):
            await store.append(_user(2, "the same place again"))
    elif step == "commit":
        recording.failing.add("COMMIT")
        with pytest.raises(sqlite3.OperationalError, match="injected"):
            await store.append(_user(3, "never confirmed"))
    elif step == "read":
        read = "SELECT data FROM records WHERE session_id = ? ORDER BY sequence"
        recording.failing.add(read)
        with pytest.raises(sqlite3.OperationalError, match="injected"):
            store.load("s1")
        recording.failing.clear()
    else:
        recording.failing.add("COMMIT")
        with pytest.raises(sqlite3.OperationalError, match="injected"):
            store.delete_session("s1")

    assert recording.statements[-1] == "ROLLBACK"
    # Rolled back and closed: no lock, no half change, no files of an open one.
    assert _another_program_can_write(database)
    assert not log_of(database).exists()
    assert recording.opened == 2  # the store once, the other program once
    assert _sequences(store) == [1, 2]

    await store.append(_user(3, "after the failure"))
    assert _sequences(store) == [1, 2, 3]
    assert recording.opened == 3


async def test_an_open_connection_does_not_hide_a_revoked_root(
    store: SqliteCheckpointStore, root: _Root
) -> None:
    await store.append(_meta())
    root.valid = False

    with pytest.raises(RuntimeError, match="revoked"):
        await store.append(_user(2))
    with pytest.raises(RuntimeError, match="revoked"):
        store.load("s1")
    with pytest.raises(RuntimeError, match="revoked"):
        store.list_sessions()
    with pytest.raises(RuntimeError, match="revoked"):
        store.delete_session("s1")
    with pytest.raises(RuntimeError, match="revoked"):
        await store.set_title("s1", "two")

    root.valid = True
    assert _sequences(store) == [1]


async def test_the_root_is_checked_before_each_operation(
    store: SqliteCheckpointStore, root: _Root
) -> None:
    await store.append(_meta())
    for operation in (
        lambda: store.load("s1"),
        store.list_sessions,
        lambda: store.delete_session("s1"),
    ):
        before = root.checks
        operation()
        assert root.checks > before
    before = root.checks
    await store.append(_user(2))
    assert root.checks > before


async def test_close_leaves_one_ordinary_file_and_can_be_repeated(
    store: SqliteCheckpointStore, database: Path, recording: SqliteRecording
) -> None:
    store.close()  # nothing opened yet
    await store.append(_meta())
    await store.append(_user(2))

    store.close()
    store.close()

    assert journal_mode_bytes(database) == _ORDINARY
    assert [path.name for path in database.parent.iterdir()] == [database.name]
    # Windows refuses this while the file is open.
    moved = database.parent.with_name("moved")
    os.rename(database.parent, moved)
    os.rename(moved, database.parent)

    assert _sequences(store) == [1, 2]  # opened again on the next use
    assert recording.opened == 2


@pytest.mark.parametrize("reason", ["switch", "root"])
async def test_close_releases_the_file_when_only_the_switch_fails(
    store: SqliteCheckpointStore,
    database: Path,
    root: _Root,
    recording: SqliteRecording,
    reason: str,
) -> None:
    await store.append(_meta())
    if reason == "switch":
        recording.failing.add("PRAGMA journal_mode=DELETE")
    else:
        root.valid = False

    store.close()

    assert journal_mode_bytes(database) == _WAL
    moved = database.parent.with_name("moved")
    os.rename(database.parent, moved)
    os.rename(moved, database.parent)
    root.valid = True
    recording.failing.clear()
    assert _sequences(store) == [1]


def test_close_reports_another_failure_and_can_be_repeated(
    store: SqliteCheckpointStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.initialize()
    kept = store._kept
    assert kept is not None

    class _Refuses:
        def execute(self, sql: str) -> sqlite3.Cursor:
            return kept.execute(sql)

        def close(self) -> None:
            raise sqlite3.OperationalError("injected close failure")

    monkeypatch.setattr(store, "_kept", _Refuses())
    with pytest.raises(sqlite3.OperationalError, match="close failure"):
        store.close()
    assert store._kept is not None

    monkeypatch.setattr(store, "_kept", kept)
    store.close()
    assert store._kept is None
