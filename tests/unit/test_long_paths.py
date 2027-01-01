"""The file stores work below a root that is longer than Windows opens by default.

Windows refuses a path of 260 characters or more, and a new directory of 248 or
more, unless the machine allows long paths. The same tests pass on any system
without that limit. #34
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from loopplane.artifacts import ArtifactsInUseError, ArtifactStore
from loopplane.checkpoint import FileCheckpointStore, SqliteCheckpointStore
from loopplane.checkpoint.records import (
    ReplacementDecisionRecord,
    ReplacementDecisionRecordPayload,
    SessionMetaPayload,
    SessionMetaRecord,
)
from loopplane.host import (
    DesktopActiveGenerationProvider,
    DesktopPortableSnapshotProvider,
    DesktopRuntimeStorageInitializer,
    DesktopStorageAuthorityFactory,
)
from loopplane.long_paths import openable_path
from loopplane.model.content import TextBlock
from tests.sqlite_recording import journal_mode_bytes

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
        _reach(root).mkdir(parents=True, exist_ok=True)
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
        payload=SessionMetaPayload(created_at=now, label="kept", principal_id="owner"),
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


@pytest.mark.parametrize("length", _LENGTHS)
async def test_a_desktop_store_works_below_a_long_root(
    long_root: Callable[[int], Path], length: int
) -> None:
    """The desktop app checks each file again when it starts, and has to accept it."""

    profile = long_root(length - len("/generation-storage/g0"))
    root = profile / "generation-storage" / "g0"
    _reach(root).mkdir(parents=True)
    initializer = DesktopRuntimeStorageInitializer()
    assert initializer.initialize(root).ok
    lease = DesktopStorageAuthorityFactory(profile).acquire(root)
    try:
        store = ArtifactStore(lease.root, validate_root=lease.validate)
        reference = await _offload(store)

        assert store.retrieve(_SESSION, reference) == "kept"
        assert (_reach(root) / _SESSION / "artifacts" / f"{reference}.txt").is_file()
        assert initializer.validate(root).ok

        store.delete_session(_SESSION)
        assert store.retrieve(_SESSION, reference) is None
    finally:
        lease.close()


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
    _link(place, moved)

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


async def _stored_session(storage: Path) -> None:
    """A desktop storage folder with one session and its one result file."""

    checkpoints = SqliteCheckpointStore(_reach(storage) / "checkpoints.sqlite3")
    await checkpoints.append(_record(_SESSION))
    reference = await _offload(ArtifactStore(_reach(storage)))
    now = datetime.now(UTC)
    await checkpoints.append(
        ReplacementDecisionRecord(
            session_id=_SESSION,
            sequence=2,
            recorded_at=now,
            payload=ReplacementDecisionRecordPayload(
                artifact_reference=reference,
                replaced_call_id="c1",
                preview="k",
                decided_at=now,
            ),
        )
    )


def _add_profile(tree: Path) -> None:
    profile = {
        "preferences": {},
        "principal_id": "owner",
        "profile_id": "profile",
        "projects": [],
        "schema_version": 1,
        "workspace_references": [],
    }
    (_reach(tree) / "profile").mkdir()
    (_reach(tree) / "profile" / "profile.json").write_text(
        json.dumps(profile, separators=(",", ":")), encoding="utf-8"
    )


def _link(place: Path, target: Path) -> None:
    """Move ``place`` to the short ``target`` and leave a link to it."""

    _reach(place).rename(target)
    if _WINDOWS:
        import _winapi

        _winapi.CreateJunction(str(target), str(_reach(place)))
    else:
        place.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize(
    ("storage_length", "copy_length"),
    [(0, 300), (300, 0), (165, 165), (200, 235), (300, 300)],
)
async def test_a_snapshot_is_the_same_below_a_short_and_a_long_root(
    long_root: Callable[[int], Path], storage_length: int, copy_length: int
) -> None:
    short = long_root(0)
    storage, copy, other = (
        long_root(length) / name
        for length, name in ((storage_length, "s"), (copy_length, "c"), (0, "o"))
    )
    for folder in (storage, copy, other):
        _reach(folder).mkdir()
    await _stored_session(storage)
    shutil.copytree(_reach(storage), _reach(short / "same"))

    exported = DesktopPortableSnapshotProvider(storage).export_snapshot(copy)
    expected = DesktopPortableSnapshotProvider(short / "same").export_snapshot(other)

    assert exported.ok, exported.reason
    assert (exported, exported.entry_count) == (expected, 3)
    assert _tree(copy) == _tree(other)
    for tree in (copy, other):
        _add_profile(tree)
    provider = DesktopPortableSnapshotProvider(storage)
    validated = provider.validate_snapshot(copy)
    assert validated.ok, validated.reason
    assert validated == provider.validate_snapshot(other)
    probe = DesktopActiveGenerationProvider().probe
    assert probe(
        {"generation_root": str(copy), "runtime_storage_root": str(storage)}
    ) == {
        "checkpoint_state": "initialized",
        "artifact_state": "initialized",
        "schema_version": 1,
    }
    (_reach(copy) / "artifacts" / _SESSION / "more.txt").write_bytes(b"")
    assert not provider.validate_snapshot(copy).ok


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(_reach(root)).as_posix(): path.read_bytes()
        for path in _reach(root).rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("length", [0, 200, 300])
@pytest.mark.parametrize("linked", ["root", "session", "artifacts"])
async def test_a_snapshot_refuses_a_link_below_a_long_root(
    tmp_path: Path, long_root: Callable[[int], Path], length: int, linked: str
) -> None:
    storage = long_root(length) / "s"
    copy = tmp_path / "c"
    for folder in (storage, copy):
        _reach(folder).mkdir()
    await _stored_session(storage)
    provider = DesktopPortableSnapshotProvider(storage)
    assert provider.export_snapshot(copy).ok
    tree = storage.with_name("t")
    shutil.copytree(copy, _reach(tree))
    assert provider.validate_snapshot(tree).ok
    places = {
        "root": (storage, tree),
        "session": (storage / _SESSION, tree / "artifacts"),
        "artifacts": (
            storage / _SESSION / "artifacts",
            tree / "artifacts" / _SESSION,
        ),
    }[linked]
    for number, place in enumerate(places):
        _link(place, tmp_path / f"m{number}")
    empty = tmp_path / "e"
    empty.mkdir()

    exported = provider.export_snapshot(empty)

    assert exported.reason == "artifact_provenance_unavailable"
    assert not DesktopRuntimeStorageInitializer().validate(storage).ok
    # In a staged copy Windows has always let a junction below the root pass.
    accepted = _WINDOWS and linked != "root"
    assert provider.validate_snapshot(tree).ok is accepted


async def test_an_error_of_a_snapshot_names_the_plain_path(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    storage = root / "s"
    _reach(storage).mkdir()
    await _stored_session(storage)
    profile = root / "profile.json"

    with pytest.raises(FileNotFoundError) as missing:
        DesktopActiveGenerationProvider().probe(
            {"runtime_storage_root": str(storage), "profile_path": str(profile)}
        )
    with pytest.raises(ValueError) as refused:
        DesktopStorageAuthorityFactory(root).acquire(root / "generation-storage" / "g0")

    for error in (missing.value, refused.value):
        assert str(root) in _messages(error)
        assert _VERBATIM not in _messages(error)


async def test_a_hard_end_is_repaired_below_a_long_root(
    long_root: Callable[[int], Path],
) -> None:
    root = long_root(300)
    generation = root / "generation-storage" / "g0"
    _reach(generation).mkdir(parents=True)
    await _stored_session(generation)
    database = _reach(generation) / "checkpoints.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA journal_mode=WAL").fetchall()
    connection.close()
    assert journal_mode_bytes(database) == b"\x02\x02"

    DesktopRuntimeStorageInitializer().repair_after_hard_end(root)

    assert journal_mode_bytes(database) == b"\x01\x01"
    assert DesktopRuntimeStorageInitializer().validate(generation).ok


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
