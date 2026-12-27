"""Shared contract suite over both checkpoint backends (contracts/checkpoint-store.md).

One parametrized suite drives ``FileCheckpointStore`` and ``SqliteCheckpointStore``
(also with one kept connection, as the desktop uses it) through the
``CheckpointStore`` Protocol, asserting that append/load ordering, value
round-trip, corrupt-record skipping, missing-store empty listing, recency-ordered
listing, and per-session append serialization are equivalent across both backends
(FR-006, FR-007). Backend-specific mechanics (how a corrupt record is injected) live in
the parametrized fixture; every test body is backend-agnostic.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import textwrap
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import pytest

from loopplane.checkpoint import (
    CheckpointStore,
    FileCheckpointStore,
    PostgresCheckpointStore,
    SessionMetaRecord,
    SqliteCheckpointStore,
    UserInputRecord,
    rebuild_session,
)
from loopplane.checkpoint import file as checkpoint_file
from loopplane.model.content import TextBlock
from tests import pg_stub
from tests.sqlite_recording import (
    DOES_NOT_WAIT,
    WAITS,
    record_sqlite,
    stop_at_second_insert,
)

pytestmark = pytest.mark.anyio

_T0 = datetime(2026, 6, 13, 12, 0, 0, tzinfo=UTC)


def _meta(
    session_id: str,
    sequence: int = 1,
    recorded_at: datetime = _T0,
    principal_id: str | None = None,
) -> SessionMetaRecord:
    return SessionMetaRecord(
        session_id=session_id,
        sequence=sequence,
        recorded_at=recorded_at,
        payload={
            "created_at": recorded_at,
            "label": "test session",
            "principal_id": principal_id,
        },
    )


def _user(
    session_id: str, sequence: int, text: str, recorded_at: datetime = _T0
) -> UserInputRecord:
    return UserInputRecord(
        session_id=session_id,
        sequence=sequence,
        recorded_at=recorded_at,
        payload={"blocks": [TextBlock(text=text)]},
    )


def test_sqlite_initialize_rejects_incompatible_existing_schema(
    tmp_path: Path,
) -> None:
    """Initialization validates rather than silently accepting an old table."""

    db_path = tmp_path / "checkpoints.sqlite3"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE records (session_id TEXT, data TEXT)")
    before = db_path.read_bytes()

    with pytest.raises(sqlite3.DatabaseError, match="incompatible checkpoint schema"):
        SqliteCheckpointStore(db_path).initialize()

    assert db_path.read_bytes() == before


@pytest.mark.parametrize(
    "extra_sql",
    [
        "CREATE TABLE unexpected (value TEXT)",
        "CREATE VIEW unexpected AS SELECT session_id FROM records",
        "CREATE INDEX unexpected ON records(recorded_at)",
        (
            "CREATE TRIGGER unexpected_insert AFTER INSERT ON records "
            "BEGIN SELECT 1; END"
        ),
        (
            "CREATE TRIGGER unexpected_delete AFTER DELETE ON records "
            "BEGIN SELECT 1; END"
        ),
    ],
)
def test_sqlite_initialize_rejects_extra_schema_objects(
    tmp_path: Path,
    extra_sql: str,
) -> None:
    """Serving storage owns one table and no executable schema extensions."""

    db_path = tmp_path / "checkpoints.sqlite3"
    SqliteCheckpointStore(db_path).initialize()
    with sqlite3.connect(db_path) as connection:
        connection.execute(extra_sql)
    before = db_path.read_bytes()

    with pytest.raises(sqlite3.DatabaseError, match="incompatible checkpoint schema"):
        SqliteCheckpointStore(db_path).initialize()

    assert db_path.read_bytes() == before


@dataclass
class _Backend:
    """A backend under test: a factory for a fresh store on the same backing, plus a
    backend-specific way to inject a corrupt record into a session and to make the
    next write fail after some of its records."""

    open: Callable[[], CheckpointStore]
    corrupt: Callable[[str], None]
    break_next_write: Callable[[], None]


@pytest.fixture(params=["file", "sqlite", "sqlite-kept-open", "postgres"])
def backend(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[_Backend]:
    if request.param == "file":

        def corrupt_file(session_id: str) -> None:
            record_file = next((tmp_path / session_id).glob("*.jsonl"))
            with record_file.open("a", encoding="utf-8") as handle:
                handle.write("{this is not valid json\n")

        def fail_the_rename() -> None:
            replace = checkpoint_file._replace

            def fail_once(source: Path, target: Path) -> None:
                monkeypatch.setattr(checkpoint_file, "_replace", replace)
                raise OSError("injected failure")

            monkeypatch.setattr(checkpoint_file, "_replace", fail_once)

        yield _Backend(
            open=lambda: FileCheckpointStore(tmp_path),
            corrupt=corrupt_file,
            break_next_write=fail_the_rename,
        )
        return

    if request.param == "postgres":
        pytest.importorskip("psycopg")
        pg_stub.patch_psycopg(monkeypatch)
        conninfo = f"postgresql://stub/{tmp_path.name}"
        yield _Backend(
            open=lambda: PostgresCheckpointStore(conninfo),
            corrupt=lambda session_id: pg_stub.corrupt(conninfo, session_id),
            break_next_write=lambda: pg_stub.fail_second_insert(monkeypatch),
        )
        return

    db_path = tmp_path / "checkpoints.sqlite3"

    def corrupt_sqlite(session_id: str) -> None:
        connection = sqlite3.connect(db_path)
        try:
            connection.execute(
                "INSERT INTO records(session_id, sequence, recorded_at, data) "
                "VALUES (?, ?, ?, ?)",
                (session_id, 9999, _T0.isoformat(), "{this is not valid json"),
            )
            connection.commit()
        finally:
            connection.close()

    opened: list[SqliteCheckpointStore] = []

    def open_sqlite() -> SqliteCheckpointStore:
        keep_open = request.param == "sqlite-kept-open"
        opened.append(SqliteCheckpointStore(db_path, keep_open=keep_open))
        return opened[-1]

    def fail_the_second_insert() -> None:
        def fail() -> None:
            raise sqlite3.OperationalError("injected failure")

        for store in opened:
            store.close()  # a kept connection from before would not fail
        monkeypatch.setattr(sqlite3, "connect", stop_at_second_insert(fail))

    yield _Backend(
        open=open_sqlite,
        corrupt=corrupt_sqlite,
        break_next_write=fail_the_second_insert,
    )
    for store in opened:
        store.close()


async def test_append_then_load_returns_records_in_order(backend: _Backend) -> None:
    store = backend.open()
    await store.append(_meta("s1"))
    await store.append(_user("s1", 2, "hello"))
    await store.append(_user("s1", 3, "again"))

    records, problems = backend.open().load("s1")

    assert problems == []
    assert [r.record_kind for r in records] == [
        "session-meta",
        "user-input",
        "user-input",
    ]
    assert [r.sequence for r in records] == [1, 2, 3]


async def test_load_round_trips_record_values(backend: _Backend) -> None:
    store = backend.open()
    await store.append(_meta("s1"))
    original = _user("s1", 2, "round trip")
    await store.append(original)

    records, _ = backend.open().load("s1")

    assert records[1] == original


async def test_corrupt_record_is_skipped_and_reported(backend: _Backend) -> None:
    store = backend.open()
    await store.append(_meta("s1"))
    await store.append(_user("s1", 2, "first"))
    backend.corrupt("s1")
    await store.append(_user("s1", 3, "second"))

    records, problems = backend.open().load("s1")

    assert len(problems) == 1
    assert [r.record_kind for r in records] == [
        "session-meta",
        "user-input",
        "user-input",
    ]


def test_missing_store_is_empty(backend: _Backend) -> None:
    store = backend.open()  # nothing written yet
    assert store.load("nope") == ([], [])
    assert store.list_sessions() == []


async def test_lists_sessions_most_recent_first(backend: _Backend) -> None:
    store = backend.open()
    await store.append(_meta("older", 1, _T0))
    await anyio.sleep(0.02)
    await store.append(_meta("newer", 1, _T0 + timedelta(seconds=1)))
    await anyio.sleep(0.02)
    await store.append(_user("older", 2, "a late message", _T0 + timedelta(seconds=2)))

    summaries = store.list_sessions()

    assert [summary.session_id for summary in summaries] == ["older", "newer"]
    assert summaries[0].label == "test session"
    assert summaries[0].created_at == _T0


async def test_concurrent_appends_to_one_session_all_land(backend: _Backend) -> None:
    store = backend.open()
    await store.append(_meta("s1"))

    async def writer(start: int) -> None:
        for offset in range(25):
            await store.append(_user("s1", start + offset, f"m{start + offset}"))

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(writer, 100)
        task_group.start_soon(writer, 200)

    records, problems = backend.open().load("s1")

    assert problems == []
    assert len(records) == 51  # meta + 2 * 25


async def test_list_sessions_surfaces_principal_id(backend: _Backend) -> None:
    store = backend.open()
    await store.append(_meta("s1", principal_id="alice"))

    (summary,) = backend.open().list_sessions()

    assert summary.principal_id == "alice"


async def test_set_title_latest_wins(backend: _Backend) -> None:
    # 030: rename appends a fresh session-meta; the latest title wins in the
    # listing and on rebuild, with creation time + owner preserved.
    store = backend.open()
    await store.append(_meta("s1", principal_id="alice"))
    await store.set_title("s1", "First")
    await store.set_title("s1", "Second")

    (summary,) = backend.open().list_sessions()
    assert summary.label == "Second"
    assert summary.created_at == _T0
    assert summary.principal_id == "alice"

    records, _ = backend.open().load("s1")
    assert rebuild_session(records).label == "Second"


async def test_delete_session_removes_and_is_idempotent(backend: _Backend) -> None:
    # 030: deletion is durable and idempotent on an unknown id.
    store = backend.open()
    await store.append(_meta("s1"))
    await store.append(_user("s1", 2, "hello"))
    assert [s.session_id for s in backend.open().list_sessions()] == ["s1"]

    backend.open().delete_session("s1")
    assert backend.open().list_sessions() == []
    assert backend.open().load("s1") == ([], [])

    backend.open().delete_session("s1")  # idempotent — no error on a second delete


async def test_write_new_session_writes_every_record(backend: _Backend) -> None:
    records = [_user("s1", 1, "hello"), _user("s1", 2, "again"), _meta("s1", 3)]

    await backend.open().write_new_session(records)

    assert backend.open().load("s1") == (records, [])
    (summary,) = backend.open().list_sessions()
    assert (summary.session_id, summary.label) == ("s1", "test session")
    # It goes on like any other session.
    await backend.open().append(_user("s1", 4, "after"))
    assert len(backend.open().load("s1")[0]) == 4


@pytest.mark.parametrize("existing", ["records", "only a corrupt record"])
async def test_write_new_session_refuses_a_session_with_records(
    backend: _Backend, existing: str
) -> None:
    store = backend.open()
    await store.append(_meta("s1"))
    if existing != "records":
        store.delete_session("s1")
        await store.append(_meta("other"))
        if isinstance(store, FileCheckpointStore):
            store._record_file("s1").parent.mkdir()
            store._record_file("s1").write_text("{not a record\n", encoding="utf-8")
        else:
            backend.corrupt("s1")
    before = backend.open().load("s1")
    assert before != ([], [])

    with pytest.raises(ValueError, match="already has records"):
        await backend.open().write_new_session([_user("s1", 20, "x"), _meta("s1", 21)])

    assert backend.open().load("s1") == before


@pytest.mark.parametrize(
    "records",
    [
        [],
        [_user("s1", 1, "x"), _meta("s2", 2)],
        [_user("s1", 1, "x"), _meta("s1", 1)],
        [_user("s1", 2, "x"), _meta("s1", 1)],
    ],
    ids=["none", "two sessions", "a repeated number", "falling numbers"],
)
async def test_write_new_session_refuses_what_is_not_one_session(
    backend: _Backend, records: list[UserInputRecord | SessionMetaRecord]
) -> None:
    with pytest.raises(ValueError, match="one session"):
        await backend.open().write_new_session(records)
    assert backend.open().list_sessions() == []
    assert backend.open().load("s1") == ([], [])


async def test_a_failure_in_the_middle_of_write_new_session_leaves_nothing(
    backend: _Backend, tmp_path: Path
) -> None:
    records = [_user("s1", 1, "hello"), _user("s1", 2, "again"), _meta("s1", 3)]
    store = backend.open()
    await store.append(_meta("s0"))
    entries = {path.name for path in tmp_path.iterdir()}
    backend.break_next_write()

    with pytest.raises(Exception, match="injected failure"):
        await store.write_new_session(records)

    assert backend.open().load("s1") == ([], [])
    assert [item.session_id for item in backend.open().list_sessions()] == ["s0"]
    if isinstance(store, FileCheckpointStore):
        assert {path.name for path in tmp_path.iterdir()} == entries
    await store.write_new_session(records)
    assert backend.open().load("s1") == (records, [])


_STOPPED_IN_THE_MIDDLE = """
    import os, sqlite3, sys
    from datetime import UTC, datetime
    from pathlib import Path

    import anyio

    from loopplane.checkpoint import (
        FileCheckpointStore, SessionMetaRecord, SqliteCheckpointStore, UserInputRecord
    )
    from loopplane.checkpoint import file
    from tests.sqlite_recording import stop_at_second_insert

    kind, root = sys.argv[1], Path(sys.argv[2])
    sqlite3.connect = stop_at_second_insert(lambda: os._exit(17))
    file._replace = lambda source, target: os._exit(17)
    if kind == "file":
        store = FileCheckpointStore(root)
    else:
        store = SqliteCheckpointStore(
            root / "checkpoints.sqlite3", keep_open=kind == "sqlite-kept-open"
        )
    now = datetime(2026, 6, 13, tzinfo=UTC)
    common = {"session_id": "s1", "recorded_at": now}
    anyio.run(
        store.write_new_session,
        [
            UserInputRecord(sequence=1, payload={"blocks": []}, **common),
            SessionMetaRecord(sequence=2, payload={"created_at": now}, **common),
        ],
    )
"""


@pytest.mark.parametrize("kind", ["file", "sqlite", "sqlite-kept-open"])
async def test_a_process_that_ends_in_the_middle_leaves_no_session(
    tmp_path: Path, kind: str
) -> None:
    ended = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(_STOPPED_IN_THE_MIDDLE), kind, tmp_path],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert ended.returncode == 17, ended.stderr

    store: CheckpointStore = (
        FileCheckpointStore(tmp_path)
        if kind == "file"
        else SqliteCheckpointStore(tmp_path / "checkpoints.sqlite3")
    )
    assert store.list_sessions() == []
    assert store.load("s1") == ([], [])
    records = [_user("s1", 1, "hello"), _meta("s1", 2)]
    await store.write_new_session(records)
    assert store.load("s1") == (records, [])


async def test_a_new_session_waits_for_the_disk_on_a_kept_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR 0027 D3: the project list and the stored results depend on it."""

    recording = record_sqlite(monkeypatch)
    store = SqliteCheckpointStore(tmp_path / "checkpoints.sqlite3", keep_open=True)
    await store.append(_user("s0", 1, "does not wait"))
    assert recording.commits[-1] == DOES_NOT_WAIT

    await store.write_new_session([_user("s1", 1, "hello"), _user("s1", 2, "again")])

    assert recording.commits[-1] == WAITS
    store.close()


async def test_the_file_store_syncs_a_new_session_before_it_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []
    fsync, replace = os.fsync, checkpoint_file._replace
    monkeypatch.setattr(os, "fsync", lambda fd: (steps.append("sync"), fsync(fd)))
    monkeypatch.setattr(
        checkpoint_file,
        "_replace",
        lambda *paths: (steps.append("rename"), replace(*paths)),
    )

    await FileCheckpointStore(tmp_path).write_new_session([_meta("s1")])

    assert steps == ["sync", "rename"]


async def test_the_file_store_waits_for_a_new_session_that_is_held_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scanner that holds the file refuses the rename for a moment (Windows)."""

    replace = os.replace
    refused: list[Path] = []

    def held_once(source: Path, target: Path) -> None:
        if not refused:
            refused.append(source)
            raise PermissionError("held by a scanner")
        replace(source, target)

    monkeypatch.setattr(os, "replace", held_once)
    store = FileCheckpointStore(tmp_path)

    await store.write_new_session([_meta("s1")])

    assert refused
    assert store.load("s1") == ([_meta("s1")], [])


async def test_a_file_held_for_long_tells_the_first_error_and_leaves_no_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What holds the temporary file against the rename also refuses its removal."""

    def held_rename(source: Path, target: Path) -> None:
        raise PermissionError("the rename was refused")

    def held_removal(path: Path, missing_ok: bool = False) -> None:
        raise PermissionError("the removal was refused")

    monkeypatch.setattr(os, "replace", held_rename)
    monkeypatch.setattr(Path, "unlink", held_removal)
    store = FileCheckpointStore(tmp_path)

    with pytest.raises(PermissionError, match="the rename was refused"):
        await store.write_new_session([_meta("s1")])

    assert not (tmp_path / "s1").exists()
    assert store.list_sessions() == []
