"""What the desktop's records survive, and what start-up repairs (ADR 0027)."""

from __future__ import annotations

import os
import random
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import anyio
import pytest

from loopplane.checkpoint.records import (
    CheckpointRecord,
    ReplacementDecisionRecord,
    ToolResultRecord,
)
from loopplane.host import DesktopRuntimeStorageInitializer, LoopPlaneHost
from loopplane.model import ScriptedModel
from tests.sqlite_recording import (
    copy_after_power_failure,
    journal_mode_bytes,
    leave_a_journal,
    log_of,
    record_sqlite,
)

from .conftest import (
    RESULT_RECORDS,
    EventCollector,
    multi_text_model,
    with_big_result,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SIDECAR = REPO_ROOT / "apps" / "desktop" / "sidecar"
if str(SIDECAR) not in sys.path:
    sys.path.insert(0, str(SIDECAR))

from projects import ProjectStore  # noqa: E402
from runtime import DesktopRuntimeOwner  # noqa: E402

_WAL = b"\x02\x02"
_ORDINARY = b"\x01\x01"


def _bootstrap(root: Path) -> DesktopRuntimeOwner:
    from bridge import bootstrap_desktop_owner

    return bootstrap_desktop_owner(root)


def _attach(
    owner: DesktopRuntimeOwner,
    model: ScriptedModel | None = None,
    big_result: str | None = None,
) -> LoopPlaneHost:
    from bridge import desktop_runtime_config

    config = desktop_runtime_config(
        model=model or multi_text_model("one", "two"),
        profile_root=owner.profile_root,
        generation_id=owner.generation_id,
    )
    if big_result is not None:
        config = with_big_result(config, big_result)
    return owner.attach_host(config)


def _stop(owner: DesktopRuntimeOwner) -> None:
    anyio.run(owner.close_host)
    owner.release()


def _run(owner: DesktopRuntimeOwner, host: LoopPlaneHost) -> str:
    principal_id = owner.ensure_profile_state().principal_id

    async def run() -> str:
        outcome = await host.run("go", EventCollector(), principal_id=principal_id)
        return outcome.session_id

    return anyio.run(run)


def _sessions(root: Path) -> dict[str, tuple[str | None, list[CheckpointRecord]]]:
    """Start the profile as the app does; label and records per conversation."""

    owner = _bootstrap(root)
    try:
        host = _attach(owner)
        store = host._assembled.checkpoint_store
        assert store is not None
        found: dict[str, tuple[str | None, list[CheckpointRecord]]] = {}
        for item in host.list_sessions():
            records, problems = store.load(item.session_id)
            assert problems == []
            found[item.session_id] = (item.label, records)
        return found
    finally:
        _stop(owner)


def _database(root: Path, generation_id: str = "g0") -> Path:
    return root / "generation-storage" / generation_id / "checkpoints.sqlite3"


def _copy(source: Path, destination: Path) -> Path:
    ignored = shutil.ignore_patterns("profile-owner.lock", "*-shm")
    shutil.copytree(source, destination, ignore=ignored)
    return destination


def _mark_as_wal(database: Path) -> None:
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.close()
    assert journal_mode_bytes(database) == _WAL


@pytest.fixture(scope="module")
def closed_profile(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, str]:
    """A profile with one conversation, closed as the app closes it."""

    root = tmp_path_factory.mktemp("closed") / "profile"
    owner = _bootstrap(root)
    try:
        session_id = _run(owner, _attach(owner))
    finally:
        _stop(owner)
    return root, session_id


@pytest.fixture
def profile(tmp_path: Path, closed_profile: tuple[Path, str]) -> tuple[Path, str]:
    source, session_id = closed_profile
    return _copy(source, tmp_path / "profile"), session_id


@pytest.mark.parametrize("left", ["journal", "torn", "log", "mark"])
def test_start_finishes_what_a_hard_end_left(
    tmp_path: Path, profile: tuple[Path, str], left: str
) -> None:
    source, session_id = profile
    root = tmp_path / "after"
    if left in ("journal", "torn"):  # a hard end of a release before this one
        leave_a_journal(_database(source), lambda: _copy(source, root))
        if left == "torn":  # the power failed while the first page was written
            with _database(root).open("r+b") as handle:
                handle.write(bytes(512))
        look = sqlite3.connect(f"{_database(root).as_uri()}?mode=ro", uri=True)
        with pytest.raises(sqlite3.DatabaseError):
            look.execute("SELECT count(*) FROM records").fetchone()
        look.close()
    elif left == "log":
        owner = _bootstrap(source)
        host = _attach(owner)
        anyio.run(host.set_session_title, session_id, "newest")
        _copy(source, root)
        _stop(owner)
        assert b"newest" in log_of(_database(root)).read_bytes()
    else:  # only the last step of a clean end is missing
        _copy(source, root)
        _mark_as_wal(_database(root))

    owner = _bootstrap(root)
    owner.release()

    # Repaired before the checks, so before any Host exists.
    assert journal_mode_bytes(_database(root)) == _ORDINARY
    assert [path.name for path in _database(root).parent.glob("checkpoints*")] == [
        "checkpoints.sqlite3"
    ]
    sessions = _sessions(root)
    assert list(sessions) == [session_id]
    assert (sessions[session_id][0] == "newest") is (left == "log")


def test_start_repairs_every_generation_and_no_other_copy(
    profile: tuple[Path, str],
) -> None:
    root, _session_id = profile
    closed = _database(root).read_bytes()
    folders = {
        "previous": root / "generation-storage" / "previous",
        "staging": root / "generation-storage" / f".previous.{'0' * 32}.tmp",
        "published": root / "generations" / "previous" / "sessions",
    }
    for folder in folders.values():
        folder.mkdir(parents=True)
        (folder / "checkpoints.sqlite3").write_bytes(closed)
        _mark_as_wal(folder / "checkpoints.sqlite3")
    unchanged = (folders["published"] / "checkpoints.sqlite3").read_bytes()

    DesktopRuntimeStorageInitializer().repair_after_hard_end(root)

    modes = {
        name: journal_mode_bytes(folder / "checkpoints.sqlite3")
        for name, folder in folders.items()
    }
    assert modes == {"previous": _ORDINARY, "staging": _WAL, "published": _WAL}
    assert (folders["published"] / "checkpoints.sqlite3").read_bytes() == unchanged
    assert _database(root).read_bytes() == closed


def _directory_link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        command = ["cmd", "/c", "mklink", "/J", str(link), str(target)]
        subprocess.run(command, capture_output=True, check=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize(
    "obstacle",
    ["linked_folder", "linked_file", "linked_log", "folder", "damaged", "cannot_open"],
)
def test_start_goes_on_when_a_file_cannot_be_repaired(
    tmp_path: Path,
    profile: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
    obstacle: str,
) -> None:
    """The file belongs to a generation that is not in use; it stays as it is."""

    root, session_id = profile
    outside = tmp_path / "outside" / "checkpoints.sqlite3"
    outside.parent.mkdir()
    shutil.copyfile(_database(root), outside)
    _mark_as_wal(outside)
    database = _database(root, "previous")
    if obstacle == "linked_folder":
        _directory_link(database.parent, outside.parent)
    else:
        database.parent.mkdir()
    try:
        if obstacle == "linked_file":
            database.symlink_to(outside)
        elif obstacle == "linked_log":
            shutil.copyfile(outside, database)
            log_of(database).symlink_to(outside)
    except OSError as exc:  # pragma: no cover - platform privilege configuration
        pytest.skip(f"symlink creation unavailable: {exc.__class__.__name__}")
    if obstacle == "folder":
        database.mkdir()
    elif obstacle == "damaged":
        database.write_bytes(b"not a database" * 100)
        log_of(database).write_bytes(b"not a log")
    elif obstacle == "cannot_open":
        shutil.copyfile(outside, database)
        connect = sqlite3.connect

        def refuse(name: str | Path, **options: object) -> sqlite3.Connection:
            if "previous" in str(name):
                raise sqlite3.OperationalError("unable to open database file")
            return connect(name, **options)  # type: ignore[arg-type]

        monkeypatch.setattr(sqlite3, "connect", refuse)
    before = {
        path: path.read_bytes()
        for path in (outside, database, log_of(database))
        if path.is_file()
    }
    _mark_as_wal(_database(root))

    assert list(_sessions(root)) == [session_id]

    assert {path: path.read_bytes() for path in before} == before
    assert sorted(outside.parent.iterdir()) == [outside]
    assert journal_mode_bytes(_database(root)) == _ORDINARY
    if obstacle == "linked_folder":
        os.rmdir(database.parent) if sys.platform == "win32" else (
            database.parent.unlink()
        )


@pytest.mark.parametrize("place", ["missing", "file", "link"])
def test_repair_leaves_an_unusual_storage_folder_alone(
    tmp_path: Path, profile: tuple[Path, str], place: str
) -> None:
    source, _session_id = profile
    _mark_as_wal(_database(source))
    root = tmp_path / "other"
    root.mkdir()
    collection = root / "generation-storage"
    if place == "file":
        collection.write_text("x", encoding="utf-8")
    elif place == "link":
        _directory_link(collection, source / "generation-storage")

    DesktopRuntimeStorageInitializer().repair_after_hard_end(root)

    assert os.path.lexists(collection) is (place != "missing")
    assert journal_mode_bytes(_database(source)) == _WAL
    if place == "link":
        os.rmdir(collection) if sys.platform == "win32" else collection.unlink()


@pytest.mark.parametrize("case", ["project", *RESULT_RECORDS, "deleted"])
def test_start_after_a_power_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Every other file reached the disk; of the log only what a commit waited for."""

    recording = record_sqlite(monkeypatch)
    root = tmp_path / "profile"
    after = tmp_path / "after"
    big_result = case if case in RESULT_RECORDS else None
    owner = _bootstrap(root)
    try:
        host = _attach(owner, big_result=big_result)
        session_id = _run(owner, host)
        state = owner.ensure_profile_state()
        if case in ("project", "deleted"):
            projects = ProjectStore(state)
            project = projects.create(label="p")
            projects.assign_session(project["id"], session_id)
        if case == "deleted":
            projects.assign_session(None, session_id)
            host.delete_session(session_id)
        store = host._assembled.checkpoint_store
        assert store is not None
        written = [record.record_kind for record in store.load(session_id)[0]]
        copy_after_power_failure(root, after, recording)
    finally:
        _stop(owner)

    sessions = _sessions(after)

    if case == "deleted":
        assert sessions == {}
        return
    records = sessions[session_id][1]
    kept = [record.record_kind for record in records]
    # The simulation really lost something, and only the newest records.
    assert kept == written[: len(kept)]
    assert len(kept) < len(written)
    assert kept[0] == "session-meta"
    if big_result is not None:
        named = [
            record.payload.artifact_reference
            for record in records
            if isinstance(record, ReplacementDecisionRecord)
        ] + [
            record.payload.block.artifact_reference
            for record in records
            if isinstance(record, ToolResultRecord)
            and record.payload.block.artifact_reference is not None
        ]
        files = [path.stem for path in after.rglob("artifacts/*.txt")]
        assert named == files
        assert len(files) == 1


# A process that waits for a line, starts the profile and then writes records without
# a pause. It prints the sequence of each one that ``append`` confirmed.
_WRITER = """
import sys
from datetime import UTC, datetime
from pathlib import Path

import anyio

from loopplane.checkpoint import UserInputRecord
from loopplane.model import TextBlock
from tests.integration import test_desktop_records as shared

sys.stdin.readline()
owner = shared._bootstrap(Path(sys.argv[1]))
host = shared._attach(owner)
session_id = shared._run(owner, host)
store = host._assembled.checkpoint_store
sequence = max(record.sequence for record in store.load(session_id)[0])
print(session_id, sequence, flush=True)


async def write(sequence):
    while True:
        sequence += 1
        await store.append(
            UserInputRecord(
                session_id=session_id,
                sequence=sequence,
                recorded_at=datetime.now(UTC),
                payload={"blocks": [TextBlock(text="x" * 900)]},
            )
        )
        print(sequence, flush=True)


anyio.run(write, sequence)
"""


@pytest.mark.timeout(180)
def test_no_confirmed_record_is_lost_when_the_app_is_killed(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    # All of them load the program at the same time, and write one after another.
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(root)],
            cwd=REPO_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(6)
    ]
    try:
        _kill_one_by_one(root, writers)
    finally:
        for writer in writers:
            writer.kill()
            writer.communicate()


def _kill_one_by_one(root: Path, writers: list[subprocess.Popen[str]]) -> None:
    moments = random.Random(27)
    confirmed: dict[str, int] = {}
    for writer in writers:
        assert writer.stdin is not None
        assert writer.stdout is not None
        writer.stdin.write("go\n")
        writer.stdin.flush()
        session_id, last = writer.stdout.readline().split()
        for _ in range(moments.randrange(1, 150)):
            last = writer.stdout.readline()
        writer.kill()
        rest = writer.stdout.read()
        writer.wait()
        # A last line without its end was cut by the kill.
        complete = rest[: rest.rfind("\n") + 1].split()
        confirmed[session_id] = int(complete[-1] if complete else last)

        sessions = _sessions(root)

        assert set(sessions) == set(confirmed)
        for known, sequence in confirmed.items():
            found = [record.sequence for record in sessions[known][1]]
            # Without a gap, and perhaps one more than was confirmed in time.
            assert found == list(range(1, len(found) + 1))
            assert len(found) >= sequence
