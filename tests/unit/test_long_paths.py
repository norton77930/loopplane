"""The file stores work below a root that is longer than Windows opens by default.

Windows refuses a path of 260 characters or more, and a new directory of 248 or
more, unless the machine allows long paths. The same tests pass on any system
without that limit. #34
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from loopplane.artifacts import ArtifactsInUseError, ArtifactStore
from loopplane.checkpoint import FileCheckpointStore, SqliteCheckpointStore
from loopplane.checkpoint.records import SessionMetaPayload, SessionMetaRecord
from loopplane.ledger import SqliteUsdLedger
from loopplane.ledger import file as ledger_file
from loopplane.long_paths import openable_path
from loopplane.memory.store import MemoryEntry, MemoryStore
from loopplane.model.content import TextBlock
from loopplane.webapi.replay import (
    EventReplayRecord,
    FileEventReplayStore,
    SqliteEventReplayStore,
)
from loopplane.webapi.uploads import UploadStore

pytestmark = pytest.mark.anyio

_WINDOWS = os.name == "nt"
_VERBATIM = "\\\\?\\"
_SESSION = "a" * 32
_OTHER = "b" * 32
# Some paths of the artifact store need the other form, then its files, then its
# directories, and then the root itself are over the limit.
_LENGTHS = (165, 200, 235, 300)


def _reach(path: Path) -> Path:
    """The path as the test opens it: without a length limit on every system."""

    return Path(_VERBATIM + str(path)) if _WINDOWS else path


@pytest.fixture
def long_root(tmp_path: Path) -> Iterator[Callable[[int], Path]]:
    top = tmp_path / "r"

    def make(length: int) -> Path:
        root = top
        while (missing := length - len(str(root))) > 1:
            root /= "d" * min(missing - 1, 100)
        _reach(root).mkdir(parents=True)
        return root

    yield make
    shutil.rmtree(_reach(top))


async def _offload(store: ArtifactStore, session_id: str = _SESSION) -> str:
    reference, _ = await store.offload(
        session_id=session_id, call_id="c1", outputs=[TextBlock(text="kept")]
    )
    return reference


def _record(session_id: str) -> SessionMetaRecord:
    now = datetime.now(UTC)
    return SessionMetaRecord(
        session_id=session_id,
        sequence=1,
        recorded_at=now,
        payload=SessionMetaPayload(created_at=now, label="kept"),
    )


def _messages(error: BaseException | None) -> str:
    """What the error and all errors behind it say."""

    said = []
    while error is not None:
        said.append(f"{error} {error!r} {getattr(error, 'filename', '')}")
        error = error.__cause__ or error.__context__
    return "\n".join(said).replace("\\\\", "\\")


@pytest.mark.parametrize("length", _LENGTHS)
async def test_artifacts_are_written_and_read_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    store = ArtifactStore(root)

    reference = await _offload(store)

    folder = _reach(root) / _SESSION / "artifacts"
    assert sorted(entry.name for entry in folder.iterdir()) == [
        f"{reference}.meta.json",
        f"{reference}.txt",
    ]
    assert "?" not in (folder / f"{reference}.meta.json").read_text("utf-8")
    assert store.retrieve(_SESSION, reference) == "kept"
    metadata = store.metadata(_SESSION, reference)
    assert metadata is not None
    assert (metadata.session_id, metadata.size) == (_SESSION, 4)
    assert store.retrieve(_SESSION, "0" * 32) is None


@pytest.mark.skipif(not _WINDOWS, reason="the limit is a Windows limit")
async def test_a_validated_root_gets_no_file_that_its_owner_cannot_open(
    long_root: Callable[[int], Path],
) -> None:
    """The desktop app checks each file by its usual path, and starts only then."""

    root = long_root(200)
    store = ArtifactStore(root, validate_root=lambda: None)

    with suppress(OSError):  # a machine that allows long paths has no error here
        await _offload(store)

    for entry in _reach(root).rglob("*.*"):
        assert (root / entry.relative_to(_reach(root))).is_file()


@pytest.mark.parametrize("length", _LENGTHS)
async def test_artifacts_are_copied_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    store = ArtifactStore(long_root(length))
    reference = await _offload(store)

    await store.copy_artifacts(_SESSION, _OTHER, [reference])

    assert store.retrieve(_OTHER, reference) == "kept"
    metadata = store.metadata(_OTHER, reference)
    assert metadata is not None and metadata.session_id == _OTHER


@pytest.mark.parametrize("length", _LENGTHS)
@pytest.mark.parametrize("shared", [False, True])
async def test_a_session_is_deleted_or_restored_below_a_long_root(
    long_root: Callable[[int], Path], length: int, shared: bool
) -> None:
    root = long_root(length)
    store = ArtifactStore(root)
    reference = await _offload(store)
    if shared:
        (_reach(root) / _SESSION / "records.jsonl").write_bytes(b"")

    deletion = store.prepare_session_deletion(_SESSION)
    assert deletion is not None
    assert store.retrieve(_SESSION, reference) is None
    store.rollback_session_deletion(deletion)
    assert store.retrieve(_SESSION, reference) == "kept"

    store.delete_session(_SESSION)

    left = [entry.name for entry in _reach(root).rglob("*")]
    assert left == ([_SESSION, "records.jsonl"] if shared else [])


@pytest.mark.parametrize("length", [200, 300])
@pytest.mark.parametrize("linked", ["root", "session", "artifacts"])
async def test_a_link_is_refused_below_a_long_root(
    tmp_path: Path, long_root: Callable[[int], Path], length: int, linked: str
) -> None:
    root = long_root(length)
    store = ArtifactStore(root)
    reference = await _offload(store)
    place = {
        "root": root,
        "session": root / _SESSION,
        "artifacts": root / _SESSION / "artifacts",
    }[linked]
    moved = tmp_path / "m"  # a junction to a long path cannot be made here
    _reach(place).rename(moved)
    if _WINDOWS:
        import _winapi

        _winapi.CreateJunction(str(moved), str(_reach(place)))
    else:
        place.symlink_to(moved, target_is_directory=True)

    with pytest.raises(RuntimeError):
        store.delete_session(_SESSION)

    assert [entry.name for entry in _reach(moved).rglob("*.txt")] == [
        f"{reference}.txt"
    ]


@pytest.mark.skipif(not _WINDOWS, reason="only Windows refuses to move an open file")
async def test_an_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    store = ArtifactStore(root)
    reference = await _offload(store)
    artifact = _reach(root) / _SESSION / "artifacts" / f"{reference}.txt"

    with artifact.open("rb"), pytest.raises(ArtifactsInUseError) as blocked:
        store.delete_session(_SESSION)
    (_reach(root) / _OTHER).write_bytes(b"in the way")
    with pytest.raises(OSError) as refused:
        await _offload(store, _OTHER)

    for error in (blocked.value, refused.value):
        assert str(root) in _messages(error)
        assert _VERBATIM not in _messages(error)


@pytest.mark.parametrize("length", [220, 235, 300])
async def test_file_checkpoints_work_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    store = FileCheckpointStore(root)

    await store.append(_record(_SESSION))
    await store.write_new_session([_record(_OTHER)])

    assert sorted(entry.name for entry in _reach(root).iterdir()) == [_SESSION, _OTHER]
    assert [record.session_id for record in store.load(_SESSION)[0]] == [_SESSION]
    assert {summary.session_id for summary in store.list_sessions()} == {
        _SESSION,
        _OTHER,
    }
    store.delete_session(_SESSION)
    assert [summary.session_id for summary in store.list_sessions()] == [_OTHER]


@pytest.mark.parametrize("length", [150, 190, 235])
async def test_a_deleted_session_takes_its_artifacts_along(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    checkpoints = FileCheckpointStore(root)
    await checkpoints.append(_record(_SESSION))
    await _offload(ArtifactStore(root))

    checkpoints.delete_session(_SESSION)

    assert not (_reach(root) / _SESSION).exists()


async def test_a_prepared_deletion_does_not_print_its_paths(
    long_root: Callable[[int], Path],
) -> None:
    store = ArtifactStore(long_root(300))
    await _offload(store)

    deletion = store.prepare_session_deletion(_SESSION)
    assert deletion is not None
    shown = repr(deletion)
    store.commit_session_deletion(deletion)

    assert "original=" not in shown
    assert "staged=" not in shown
    assert "d" * 20 not in shown


@pytest.mark.skipif(not _WINDOWS, reason="only Windows refuses to move an open file")
async def test_a_checkpoint_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    store = FileCheckpointStore(root)
    await store.append(_record(_SESSION))

    with (
        (_reach(root) / _SESSION / "records.jsonl").open("rb"),
        pytest.raises(OSError) as blocked,
    ):
        store.delete_session(_SESSION)

    assert str(root) in _messages(blocked.value)
    assert _VERBATIM not in _messages(blocked.value)


def _event(sequence: int) -> EventReplayRecord:
    return EventReplayRecord(
        session_id=_SESSION,
        sequence=sequence,
        principal_id="owner",
        frame=f"id: {sequence}\ndata: {{}}\n\n",
        recorded_at=datetime.now(UTC),
    )


def _sequences(store: FileEventReplayStore | SqliteEventReplayStore) -> list[int]:
    records, problems = store.load_after(_SESSION, "owner", 0, limit=10)
    assert problems == []
    return [record.sequence for record in records]


@pytest.mark.parametrize("length", [200, 235, 300])
async def test_file_event_replay_works_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    store = FileEventReplayStore(root, max_events_per_session=2)

    for sequence in (1, 2, 3):  # the third one makes the file be replaced
        await store.append(_event(sequence))

    assert [entry.name for entry in (_reach(root) / _SESSION).iterdir()] == [
        "event-replay.jsonl"
    ]
    assert _sequences(store) == [2, 3]
    store.delete_session(_SESSION)
    assert list(_reach(root).iterdir()) == []


async def test_a_replay_deletion_takes_the_deeper_files_of_the_session(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(190)  # the record file is short enough here, an artifact is not
    await _offload(ArtifactStore(root))
    store = FileEventReplayStore(root, max_events_per_session=2)
    await store.append(_event(1))

    store.delete_session(_SESSION)

    assert list(_reach(root).iterdir()) == []


# At 244 the database has a short enough path and its journal has not.
@pytest.mark.parametrize("length", [244, 300])
async def test_sqlite_event_replay_works_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    store = SqliteEventReplayStore(root / "replay.db", max_events_per_session=2)

    for sequence in (1, 2, 3):
        await store.append(_event(sequence))

    assert [entry.name for entry in _reach(root).iterdir()] == ["replay.db"]
    assert _sequences(store) == [2, 3]
    store.delete_session(_SESSION)
    assert _sequences(store) == []


@pytest.mark.skipif(not _WINDOWS, reason="only Windows refuses to move an open file")
async def test_a_replay_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    store = FileEventReplayStore(root, max_events_per_session=2)
    await store.append(_event(1))
    (_reach(root) / "blocked").write_bytes(b"in the way")

    with (
        (_reach(root) / _SESSION / "event-replay.jsonl").open("rb"),
        pytest.raises(OSError) as held,
    ):
        store.delete_session(_SESSION)
    with pytest.raises(OSError) as refused:
        await SqliteEventReplayStore(
            root / "blocked" / "replay.db", max_events_per_session=2
        ).append(_event(1))

    for error in (held.value, refused.value):
        assert str(root) in _messages(error)
        assert _VERBATIM not in _messages(error)


@pytest.mark.parametrize("length", [230, 250, 300])
def test_uploads_work_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    store = UploadStore(root)

    saved = store.save("owner", "a.txt", b"kept")

    assert sorted(entry.name for entry in _reach(root).iterdir()) == [
        saved.reference,
        f"{saved.reference}.meta.json",
    ]
    assert store.info(saved.reference) == saved
    assert store.read(saved.reference) == b"kept"


@pytest.mark.skipif(not _WINDOWS, reason="the verbatim form is a Windows form")
def test_an_upload_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300) / "uploads"
    store = UploadStore(root)
    _reach(root).rmdir()

    with pytest.raises(OSError) as refused:
        store.save("owner", "a.txt", b"kept")

    assert str(root) in _messages(refused.value)
    assert _VERBATIM not in _messages(refused.value)


@pytest.mark.parametrize("length", [190, 235, 300])
async def test_the_file_ledger_works_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    ledger = ledger_file.FileUsdLedger(root)

    await ledger.add("owner", "2027-01", Decimal("1.5"))
    total = await ledger.add("owner", "2027-01", Decimal("2"))

    assert total == ledger.get("owner", "2027-01") == Decimal("3.5")
    assert [entry.suffix for entry in _reach(root).iterdir()] == [".json"]


@pytest.mark.skipif(not _WINDOWS, reason="the verbatim form is a Windows form")
def test_a_ledger_file_has_one_lock_in_either_form(tmp_path: Path) -> None:
    path = tmp_path / "total.json"

    assert ledger_file._lock(path) is ledger_file._lock(_reach(path))


@pytest.mark.skipif(not _WINDOWS, reason="the verbatim form is a Windows form")
async def test_a_ledger_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    ledger = ledger_file.FileUsdLedger(root)
    await ledger.add("owner", "2027-01", Decimal("1"))
    (total,) = _reach(root).iterdir()
    total.unlink()
    total.mkdir()  # no file can be renamed onto a directory

    with pytest.raises(OSError) as refused:
        await ledger.add("owner", "2027-01", Decimal("1"))

    assert str(root) in _messages(refused.value)
    assert _VERBATIM not in _messages(refused.value)


# The last case has a short root: only the file's own name makes the path long.
@pytest.mark.parametrize(
    ("length", "name"),
    [(215, "n" * 40), (250, "n" * 40), (300, "n" * 40), (100, "n" * 200)],
)
def test_memory_works_below_a_long_root(
    long_root: Callable[[int], Path], length: int, name: str
) -> None:
    root = long_root(length)
    store = MemoryStore(root)
    entry = MemoryEntry(name=name, description="kept")

    store.write(entry)
    (_reach(root) / "bad.json").write_text("{", encoding="utf-8")

    entries, problems = store.scan()
    assert entries == [entry]
    assert problems == [
        "memory entry bad.json is malformed and was skipped: ValidationError"
    ]
    assert store.get(name) == entry
    assert store.delete(name) is True
    assert store.list_entries() == []
    assert store.delete(name) is False


@pytest.mark.skipif(not _WINDOWS, reason="only Windows refuses to move an open file")
def test_a_memory_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    store = MemoryStore(root)
    store.write(MemoryEntry(name="note", description="kept"))
    (entry,) = _reach(root).iterdir()

    with entry.open("rb"), pytest.raises(OSError) as held:
        store.delete("note")

    assert str(root) in _messages(held.value)
    assert _VERBATIM not in _messages(held.value)


# At 235 the database has a short enough path and its journal has not.
@pytest.mark.parametrize("length", [235, 300])
@pytest.mark.parametrize("keep_open", [False, True])
async def test_sqlite_checkpoints_work_below_a_long_root(
    long_root: Callable[[int], Path], length: int, keep_open: bool
) -> None:
    root = long_root(length)
    store = SqliteCheckpointStore(root / "checkpoints.sqlite3", keep_open=keep_open)

    store.initialize()
    await store.append(_record(_SESSION))
    await store.write_new_session([_record(_OTHER)])

    assert [record.session_id for record in store.load(_SESSION)[0]] == [_SESSION]
    assert {summary.session_id for summary in store.list_sessions()} == {
        _SESSION,
        _OTHER,
    }
    store.delete_session(_SESSION)
    assert [summary.session_id for summary in store.list_sessions()] == [_OTHER]
    store.close()
    assert [entry.name for entry in _reach(root).iterdir()] == ["checkpoints.sqlite3"]


@pytest.mark.skipif(not _WINDOWS, reason="the limit is a Windows limit")
async def test_a_validated_root_gets_no_database_that_its_owner_cannot_open(
    long_root: Callable[[int], Path],
) -> None:
    """The desktop app reads the database by its usual path."""

    root = long_root(300)
    store = SqliteCheckpointStore(
        root / "checkpoints.sqlite3", validate_root=lambda: None
    )

    with suppress(OSError, sqlite3.Error):  # a machine that allows long paths
        await store.append(_record(_SESSION))

    for entry in _reach(root).iterdir():
        assert (root / entry.name).is_file()


@pytest.mark.parametrize("length", [244, 300])
async def test_the_sqlite_ledger_works_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    root = long_root(length)
    ledger = SqliteUsdLedger(root / "ledger.db")

    await ledger.add("owner", "2027-01", Decimal("1.5"))
    total = await ledger.add("owner", "2027-01", Decimal("2"))

    assert total == ledger.get("owner", "2027-01") == Decimal("3.5")
    assert [entry.name for entry in _reach(root).iterdir()] == ["ledger.db"]


@pytest.mark.skipif(not _WINDOWS, reason="the verbatim form is a Windows form")
async def test_a_sqlite_store_error_below_a_long_root_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    (_reach(root) / "blocked").write_bytes(b"in the way")
    database = root / "blocked" / "x.db"

    with pytest.raises(OSError) as checkpoints:
        await SqliteCheckpointStore(database).append(_record(_SESSION))
    with pytest.raises(OSError) as ledger:
        await SqliteUsdLedger(database).add("owner", "2027-01", Decimal("1"))

    for error in (checkpoints.value, ledger.value):
        assert str(root) in _messages(error)
        assert _VERBATIM not in _messages(error)


def test_a_path_that_opens_as_it_is_stays_the_same() -> None:
    for path in (Path("sessions"), Path("sessions", "..", "x" * 20)):
        assert openable_path(path, room=20) is path


@pytest.mark.skipif(_WINDOWS, reason="the limit is a Windows limit")
def test_no_path_changes_on_another_system() -> None:
    path = Path("/data", "x" * 300)

    assert openable_path(path, room=300) is path


@pytest.mark.skipif(not _WINDOWS, reason="only Windows has the verbatim form")
@pytest.mark.parametrize(
    ("path", "opened"),
    [
        ("C:\\data\\", "\\\\?\\C:\\data\\"),
        # As Windows reads them: the verbatim form has no meaning for these names.
        ("C:/other/../data./", "\\\\?\\C:\\data\\"),
        ("\\\\server\\share\\", "\\\\?\\UNC\\server\\share\\"),
        ("\\\\?\\C:\\data\\", "\\\\?\\C:\\data\\"),
    ],
)
def test_a_long_path_opens_the_file_that_windows_means(path: str, opened: str) -> None:
    long = "x" * 200 + "\\" + "y" * 100

    assert str(openable_path(Path(path + long))) == opened + long


@pytest.mark.skipif(not _WINDOWS, reason="only Windows has the verbatim form")
def test_a_relative_path_is_made_absolute_before_it_is_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert openable_path(Path("sessions"), room=300) == _reach(tmp_path / "sessions")
