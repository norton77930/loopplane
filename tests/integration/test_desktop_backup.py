"""Portable Desktop backup round trip (078 T069)."""

from __future__ import annotations

import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

from loopplane.checkpoint.records import (
    AssistantMessageRecord,
    ReplacementDecisionRecord,
    SessionMetaRecord,
    TerminationRecord,
    ToolResultRecord,
    UserInputRecord,
    deserialize_record,
)
from loopplane.host import (
    DesktopStorageAuthorityFactory,
    LoopPlaneHost,
    PortableSnapshotResult,
    RuntimeConfig,
    StorageConfig,
)

from .conftest import (
    BIG_TOOL,
    EventCollector,
    big_tool_model,
    make_result_files_differ,
    text_model,
    with_big_result,
)

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from profile import ProfileState  # noqa: E402

from archive import validate_archive  # noqa: E402
from durability import initialize_runtime_storage  # noqa: E402
from methods.backup import BackupMethods  # noqa: E402
from mutation_lease import ProfileMutationLease  # noqa: E402
from projects import ProjectStore  # noqa: E402
from restore import RestoreManager  # noqa: E402

pytestmark = pytest.mark.anyio

INITIALIZE_PARAMS = {
    "protocol": {"name": "loopplane.desktop.stdio", "major": 1, "minor": 0},
    "runtime_event_schema": 1,
    "client": {"name": "test-client", "version": "0"},
    "requested_capabilities": [],
}


def _stage_manifest_declared_members(archive: Path, destination: Path) -> None:
    """Test-only staging uses the production manifest-first validation seam.

    It intentionally does not call ``ZipFile.extractall``: restore's adversarial
    extraction ownership remains T070.
    """

    manifest = validate_archive(archive)
    with zipfile.ZipFile(archive) as source:
        for entry in manifest["entries"]:
            relative = Path(str(entry["path"]))
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with (
                source.open(str(entry["path"]), "r") as reader,
                target.open("xb") as writer,
            ):
                while chunk := reader.read(64 * 1024):
                    written += len(chunk)
                    assert written <= int(entry["size"])
                    writer.write(chunk)
            assert written == entry["size"]


async def test_backup_round_trip_preserves_projects_star_preferences_and_artifact(
    tmp_path: Path,
) -> None:
    state = ProfileState.open(tmp_path / "profile")
    storage = initialize_runtime_storage(state.root, "g0")
    host = LoopPlaneHost(
        RuntimeConfig(
            model=big_tool_model(),
            tools=(BIG_TOOL,),
            storage=StorageConfig(
                authority=DesktopStorageAuthorityFactory(state.root),
                root=storage,
                checkpoint_backend="sqlite",
                # Let a replacement decision create the one result file: the
                # assertion below looks for that record. The other kind, a single
                # output over 64 KiB, has its own test (#144).
                artifact_threshold_bytes=1_000_000,
                replacement_budget_bytes=1,
            ),
        ),
        working_scope=tmp_path,
    )
    outcome = await host.run(
        "archive this",
        EventCollector(),
        principal_id=state.principal_id,
    )
    await host.set_session_starred(outcome.session_id, True)
    host.enable_desktop_portable_snapshot()

    projects = ProjectStore(state)
    project = projects.create(label="Desktop project")
    projects.assign_session(project["id"], outcome.session_id)
    state.set_preference("theme", "dark")
    # ProfileState strips transient drafts before persistence/export.
    state.save_portable({**state.load_portable(), "composer_draft": "transient"})

    exported_snapshot = tmp_path / "host-snapshot"
    exported_snapshot.mkdir()
    exported = host.export_portable_snapshot(exported_snapshot)
    assert exported.ok, exported.reason

    archive = tmp_path / "portable.zip"
    methods = BackupMethods(host, state, ProfileMutationLease())
    result = await methods.create(
        {
            "mutation_id": "backup-1",
            "acknowledgement": True,
            "destination_path": str(archive),
        }
    )

    assert result["finalized"] is True
    manifest = validate_archive(archive)
    assert manifest["disclosure"] == {"version": 1, "acknowledged": True}
    assert any(entry["content_class"] == "artifact" for entry in manifest["entries"])
    assert all(len(str(entry["sha256"])) == 64 for entry in manifest["entries"])

    staging = tmp_path / "read-only-stage"
    staging.mkdir()
    _stage_manifest_declared_members(archive, staging)
    validation = host.validate_portable_snapshot(staging)
    assert validation.ok is True

    with sqlite3.connect(staging / "sessions" / "checkpoints.sqlite3") as connection:
        rows = connection.execute(
            "SELECT data FROM records WHERE session_id = ? ORDER BY sequence",
            (outcome.session_id,),
        ).fetchall()
    records = [deserialize_record(encoded) for (encoded,) in rows]
    assert all(record is not None for record in records)
    typed_records = [record for record in records if record is not None]
    session_meta = [
        record for record in typed_records if isinstance(record, SessionMetaRecord)
    ]
    user_input = next(
        record for record in typed_records if isinstance(record, UserInputRecord)
    )
    assert session_meta
    assert all(
        record.payload.principal_id == state.principal_id for record in session_meta
    )
    assert session_meta[-1].payload.starred is True
    assert any(
        getattr(block, "text", None) == "archive this"
        for block in user_input.payload.blocks
    )
    assert any(isinstance(record, AssistantMessageRecord) for record in typed_records)
    assert any(isinstance(record, ToolResultRecord) for record in typed_records)
    assert any(
        isinstance(record, ReplacementDecisionRecord) for record in typed_records
    )
    assert any(isinstance(record, TerminationRecord) for record in typed_records)

    original_artifact = next(
        (storage / outcome.session_id / "artifacts").glob("*.txt")
    ).read_bytes()
    restored_artifact = next(
        (staging / "artifacts" / outcome.session_id).glob("*.txt")
    ).read_bytes()
    assert restored_artifact == original_artifact

    profile = json.loads((staging / "profile" / "profile.json").read_text("utf-8"))
    assert profile["projects"] == [
        {
            "id": project["id"],
            "label": "Desktop project",
            "session_ids": [outcome.session_id],
            "workspace_id": None,
        }
    ]
    assert profile["preferences"] == {"theme": "dark"}
    assert "composer_draft" not in profile
    # Preview data comes from the production staged-restore validation seam.
    preview = (
        RestoreManager(tmp_path / "restore-profile").validate_archive(archive).summary
    )
    assert preview == {
        "entry_count": manifest["totals"]["entries"],
        "project_count": 1,
        "session_count": 1,
        "artifact_count": 1,
        "has_manifest": True,
        "has_profile": True,
        "format": "loopplane.desktop.backup",
        "version": manifest["version"],
        "created_at": manifest["created_at"],
        "drafts_excluded": True,
        "relink_required": True,
    }


@pytest.mark.parametrize("difference", [None, "missing", "extra", "short_payload"])
async def test_backup_after_a_restart_with_a_large_tool_result(
    tmp_path: Path, difference: str | None
) -> None:
    """The start accepts a difference, the backup still refuses it (#144)."""

    from bridge import bootstrap_desktop_owner, desktop_runtime_config

    def config() -> RuntimeConfig:
        return desktop_runtime_config(
            model=text_model(),
            profile_root=owner.profile_root,
            generation_id=owner.generation_id,
        )

    owner = bootstrap_desktop_owner(tmp_path / "profile")
    try:
        host = owner.attach_host(with_big_result(config(), "tool-result"))
        principal_id = owner.ensure_profile_state().principal_id
        outcome = await host.run(
            "read a large file", EventCollector(), principal_id=principal_id
        )
        await owner.close_host()
    finally:
        owner.release()
    artifacts = (
        tmp_path / "profile/generation-storage/g0" / outcome.session_id / "artifacts"
    )
    payload = next(artifacts.glob("*.txt"))
    if difference is not None:
        make_result_files_differ(artifacts, difference)

    owner = bootstrap_desktop_owner(tmp_path / "profile")
    try:
        host = owner.attach_host(config())
        methods = BackupMethods(
            host, owner.ensure_profile_state(), owner.mutation_lease
        )

        async def backup(name: str) -> list[str]:
            await methods.create(
                {
                    "mutation_id": name,
                    "acknowledgement": True,
                    "destination_path": str(tmp_path / f"{name}.zip"),
                }
            )
            entries = validate_archive(tmp_path / f"{name}.zip")["entries"]
            return [e["path"] for e in entries if e["content_class"] == "artifact"]

        if difference is None:
            assert await backup("whole") == [
                f"artifacts/{outcome.session_id}/{payload.name}"
            ]
            return
        with pytest.raises(RuntimeError, match="portable snapshot unavailable"):
            await backup("refused")
        assert not (tmp_path / "refused.zip").exists()
        if difference == "missing":
            # The way out for the user is to delete the conversation.
            host.bulk_delete_sessions([outcome.session_id], principal_id=principal_id)
            assert await backup("after-delete") == []
    finally:
        await owner.close_host()
        owner.release()


_LONGEST_WINDOWS_PATH = 259


def _folder_whose_deepest_copy_has(root: Path, length: int) -> Path:
    """A folder below which the deepest file of the unpacked copy has that length."""

    copy = f"/.loopplane-backup-snapshot-{'0' * 8}"
    rest = len(f"{copy}/artifacts/{'0' * 32}/{'0' * 32}.meta.json")
    folder = root / ("f" * (length - rest - len(str(root)) - 1))
    folder.mkdir()
    return folder


def _opens(folder: Path, length: int) -> bool:
    probe = folder / ("x" * (length - len(str(folder)) - 1))
    try:
        probe.write_bytes(b"")
    except OSError:
        return False
    probe.unlink()
    return True


_RESTORED = f"restore-{'0' * 32}"


# Without a large result the database has the longest path, 57 characters shorter.
@pytest.mark.parametrize(
    ("large_result", "excess", "profile_length", "generation"),
    [
        *((True, 0, 0, "g0"), (True, 1, 0, "g0"), (True, 30, 0, "g0")),
        *((False, 30, 0, "g0"), (False, 57, 0, "g0"), (False, 58, 0, "g0")),
        # Here the files of a result do not open by their usual path.
        *((True, 30, 160, "g0"), (False, 30, 160, "g0")),
        # And here, after a restore, the folder that holds them cannot be listed.
        *((True, 30, 160, _RESTORED), (False, 30, 160, _RESTORED)),
        # Windows lists a folder by a longer path than that of the folder.
        *((True, 30, length, _RESTORED) for length in range(150, 156)),
    ],
)
async def test_long_backup_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    large_result: bool,
    excess: int,
    profile_length: int,
    generation: str,
) -> None:
    """A folder without room for the unpacked copy gets no part of it (#34)."""

    name = "p" * max(1, profile_length - len(str(tmp_path)) - 1)
    state = ProfileState.open(tmp_path / name)
    storage = initialize_runtime_storage(state.root, "g0")
    (state.root / "generations" / "g0").rename(state.root / "generations" / generation)
    state.generation_id = generation
    config = RuntimeConfig(
        model=text_model(),
        storage=StorageConfig(
            authority=DesktopStorageAuthorityFactory(state.root),
            root=storage.rename(storage.with_name(generation)),
            checkpoint_backend="sqlite",
        ),
    )
    if large_result:
        config = with_big_result(config, "tool-result")
    host = LoopPlaneHost(config, working_scope=tmp_path)
    await host.run("keep this", EventCollector(), principal_id=state.principal_id)
    host.enable_desktop_portable_snapshot()
    # A deletion that could not be finished leaves this folder; it is no result.
    (config.storage.root / ".d").mkdir()
    length = _LONGEST_WINDOWS_PATH + excess
    folder = _folder_whose_deepest_copy_has(tmp_path, length)
    archive = folder / "b.zip"
    request = {
        "mutation_id": "backup",
        "acknowledgement": True,
        "destination_path": str(archive),
    }

    methods = BackupMethods(host, state, ProfileMutationLease())
    if excess > (0 if large_result else 57) and not _opens(folder, length):
        exports: list[Path] = []
        export = host.export_portable_snapshot

        def counted(destination: Path) -> PortableSnapshotResult:
            exports.append(destination)
            return export(destination)

        monkeypatch.setattr(host, "export_portable_snapshot", counted)
        with pytest.raises(RuntimeError, match="portable snapshot unavailable"):
            await methods.create(request)
        assert exports == []
        assert list(folder.iterdir()) == []
    else:
        await methods.create(request)
        kinds = {
            entry["content_class"] for entry in validate_archive(archive)["entries"]
        }
        assert ("artifact" in kinds) is large_result
        assert list(folder.iterdir()) == [archive]
    await host.aclose()


@pytest.mark.parametrize("fails", ["portable", "archive"])
async def test_no_copy_is_left_when_a_backup_fails_after_the_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    import methods.backup as backup_methods_module

    state = ProfileState.open(tmp_path / "p")
    host = LoopPlaneHost(
        with_big_result(
            RuntimeConfig(
                model=text_model(),
                storage=StorageConfig(
                    authority=DesktopStorageAuthorityFactory(state.root),
                    root=initialize_runtime_storage(state.root, "g0"),
                    checkpoint_backend="sqlite",
                ),
            ),
            "tool-result",
        ),
        working_scope=tmp_path,
    )
    await host.run("keep this", EventCollector(), principal_id=state.principal_id)
    host.enable_desktop_portable_snapshot()
    folder = tmp_path / "f"
    folder.mkdir()
    copied: list[str] = []

    def fail(*_args: object, **_kwargs: object) -> None:
        copied.extend(path.name for path in folder.glob(".loopplane-*/artifacts/*/*"))
        raise ValueError("stopped")

    if fails == "portable":
        monkeypatch.setattr(state, "load_portable", fail)
    else:
        monkeypatch.setattr(backup_methods_module, "create_backup_archive", fail)

    with pytest.raises(ValueError, match="stopped"):
        await BackupMethods(host, state, ProfileMutationLease()).create(
            {
                "mutation_id": "backup",
                "acknowledgement": True,
                "destination_path": str(folder / "b.zip"),
            }
        )
    await host.aclose()

    assert len(copied) == 2
    assert list(folder.iterdir()) == []


async def test_backup_public_seam_never_materializes_checkpoint_or_artifact_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The complete Host-export-to-archive path must use bounded streams."""

    import archive as archive_module

    import loopplane.host.snapshot as snapshot_module

    state = ProfileState.open(tmp_path / "profile")
    storage = initialize_runtime_storage(state.root, "g0")
    host = LoopPlaneHost(
        RuntimeConfig(
            model=big_tool_model(),
            tools=(BIG_TOOL,),
            storage=StorageConfig(
                authority=DesktopStorageAuthorityFactory(state.root),
                root=storage,
                checkpoint_backend="sqlite",
                artifact_threshold_bytes=1_000_000,
                replacement_budget_bytes=1,
            ),
        ),
        working_scope=tmp_path,
    )
    await host.run("stream this", EventCollector())
    host.enable_desktop_portable_snapshot()

    snapshot_read = snapshot_module._read_stable
    archive_read = archive_module._read_stable

    def forbid_unbounded_snapshot_read(path: Path) -> bytes:
        if path.name == "checkpoints.sqlite3" or path.suffix == ".txt":
            raise AssertionError("checkpoint/artifact bytes must stream")
        return snapshot_read(path)

    def forbid_unbounded_archive_read(path: Path) -> bytes:
        if path.name == "checkpoints.sqlite3" or path.suffix == ".txt":
            raise AssertionError("checkpoint/artifact bytes must stream")
        return archive_read(path)

    monkeypatch.setattr(snapshot_module, "_read_stable", forbid_unbounded_snapshot_read)
    monkeypatch.setattr(archive_module, "_read_stable", forbid_unbounded_archive_read)

    result = await BackupMethods(host, state, ProfileMutationLease()).create(
        {
            "mutation_id": "streaming-backup",
            "acknowledgement": True,
            "destination_path": str(tmp_path / "streaming.zip"),
        }
    )

    assert result["finalized"] is True


async def test_shutdown_keeps_backup_mutation_lease_and_starts_no_durable_work(
    tmp_path: Path,
) -> None:
    from bridge import build_rpc_dispatcher

    class HostSentinel:
        called = False

        def __getattr__(self, _name: str) -> object:
            self.called = True
            raise AssertionError("shutdown must not start Host durable work")

    lease = ProfileMutationLease()
    lease.acquire("backup", "backup-in-flight")
    shutdown_calls: list[str] = []

    async def shutdown_hook() -> None:
        shutdown_calls.append("closed-existing-context")

    host = HostSentinel()
    dispatcher = build_rpc_dispatcher(  # type: ignore[arg-type]
        host,
        mutation_lease=lease,
        on_shutdown=shutdown_hook,
    )
    await dispatcher.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "init",
                "method": "initialize",
                "params": INITIALIZE_PARAMS,
            }
        )
    )
    response = await dispatcher.handle_frame(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "shutdown",
                "method": "system.shutdown",
                "params": {},
            }
        )
    )

    assert response[0]["result"] == {"ok": True}
    assert shutdown_calls == ["closed-existing-context"]
    assert host.called is False
    assert lease.held_by("backup", "backup-in-flight")
