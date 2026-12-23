"""Workspace Reference / Binding (078 T035/T040)."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from profile import ProfileState  # noqa: E402

from mutation_lease import ProfileMutationLease  # noqa: E402
from workspace import WorkspaceStore  # noqa: E402


def test_bind_list_projects_safe_reference_without_path(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    state = ProfileState.open(root)
    store = WorkspaceStore(state)
    target = tmp_path / "ws"
    target.mkdir()
    ref = store.bind(target, label="Docs")
    assert "id" in ref
    assert ref["label"] == "Docs"
    assert ref["availability"] == "available"
    blob = str(ref)
    assert str(target) not in blob
    assert ":" not in blob or "file" not in blob.lower()  # no absolute path leak
    listed = store.list()
    assert len(listed) == 1
    assert str(target) not in str(listed)


def test_relink_required_blocks_binding_lookup(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    state = ProfileState.open(root)
    store = WorkspaceStore(state)
    target = tmp_path / "ws"
    target.mkdir()
    ref = store.bind(target, label="Docs")
    store.mark_relink_required(ref["id"])
    with pytest.raises(LookupError) as exc:
        store.resolve_path(ref["id"])
    assert "relink" in str(exc.value).lower()


def test_stale_identical_id_binding_ignored_until_relink(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    state = ProfileState.open(root)
    store = WorkspaceStore(state)
    target = tmp_path / "ws"
    target.mkdir()
    ref = store.bind(target, label="Docs")
    # Simulate restore: mark relink_required but leave old binding bytes.
    store.mark_relink_required(ref["id"])
    with pytest.raises(LookupError):
        store.resolve_path(ref["id"])
    # Explicit relink creates usable binding again.
    other = tmp_path / "ws2"
    other.mkdir()
    updated = store.relink(ref["id"], other)
    assert updated["id"] == ref["id"]
    assert updated["availability"] == "available"
    assert store.resolve_path(ref["id"]) == other.resolve()


def test_revalidate_requires_mutation_lease(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    state = ProfileState.open(root)
    store = WorkspaceStore(state)
    lease = ProfileMutationLease()
    target = tmp_path / "ws"
    target.mkdir()
    ref = store.bind(target, label="Docs")
    # Backup/restore owner holds lease → revalidate busy.
    lease.acquire("backup")
    with pytest.raises(RuntimeError) as exc:
        store.revalidate(ref["id"], lease=lease)
    assert (
        getattr(exc.value, "public_code", "") == "busy"
        or "busy" in str(exc.value).lower()
    )
    lease.release()
    out = store.revalidate(ref["id"], lease=lease)
    assert out["availability"] == "available"


def test_remove_reference_does_not_delete_directory(tmp_path: Path) -> None:
    root = tmp_path / "profile"
    state = ProfileState.open(root)
    store = WorkspaceStore(state)
    target = tmp_path / "ws"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("x", encoding="utf-8")
    ref = store.bind(target, label="Docs")
    store.remove(ref["id"])
    assert marker.is_file()
    assert store.list() == []


# --- 095: a workspace never overlaps the desktop's own profile ---------------


def _nested_profile(tmp_path: Path) -> tuple[WorkspaceStore, Path]:
    """A profile two folders below ``tmp_path``: tmp/a/b/profile."""

    state = ProfileState.open(tmp_path / "a" / "b" / "profile")
    return WorkspaceStore(state), state.root


def _link_dir(link: Path, target: Path) -> None:
    """A junction on Windows, a directory symbolic link elsewhere."""

    if sys.platform == "win32":
        winapi: Any = importlib.import_module("_winapi")
        winapi.CreateJunction(str(target), str(link))
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this platform or account cannot create a directory link")


def _overlapping(profile: Path, kind: str) -> Path:
    if kind == "inside":
        inside = profile / "inner"
        inside.mkdir()
        return inside
    return {
        "profile": profile,
        "parent": profile.parent,
        "grandparent": profile.parent.parent,
    }[kind]


OVERLAPPING = ["profile", "parent", "grandparent", "inside"]


@pytest.mark.parametrize("kind", OVERLAPPING)
def test_bind_refuses_a_folder_that_overlaps_the_profile(
    tmp_path: Path, kind: str
) -> None:
    store, profile = _nested_profile(tmp_path)

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.bind(_overlapping(profile, kind), label="Mine")

    assert store.list() == []


@pytest.mark.parametrize("kind", OVERLAPPING)
def test_relink_refuses_a_folder_that_overlaps_the_profile(
    tmp_path: Path, kind: str
) -> None:
    store, profile = _nested_profile(tmp_path)
    sibling = profile.parent / "ws"
    sibling.mkdir()
    ref = store.bind(sibling, label="Docs")

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.relink(ref["id"], _overlapping(profile, kind))

    assert store.resolve_path(ref["id"]) == sibling.resolve()


@pytest.mark.parametrize("name", ["ws", "profile2", "unrelated"])
def test_bind_and_relink_accept_folders_that_do_not_overlap(
    tmp_path: Path, name: str
) -> None:
    store, profile = _nested_profile(tmp_path)
    # A sibling, a sibling whose name starts with the profile's name, and a
    # folder elsewhere under the temp root.
    folder = tmp_path / name if name == "unrelated" else profile.parent / name
    folder.mkdir()

    ref = store.bind(folder, label="Docs")
    assert store.resolve_path(ref["id"]) == folder.resolve()
    assert store.relink(ref["id"], folder)["availability"] == "available"


@pytest.mark.parametrize("kind", ["grandparent", "profile", "inside"])
def test_bind_refuses_a_link_that_points_at_or_into_the_profile(
    tmp_path: Path, kind: str
) -> None:
    store, profile = _nested_profile(tmp_path)
    link = tmp_path / "link"
    _link_dir(link, _overlapping(profile, kind))

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.bind(link, label="Mine")


_SEP = "\\"
_LONG = _SEP * 2 + "?" + _SEP  # the Windows long-path prefix


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path prefixes")
def test_bind_refuses_the_long_path_spelling_of_an_ancestor(tmp_path: Path) -> None:
    store, profile = _nested_profile(tmp_path)
    spelled = Path(_LONG + str(profile.parent))
    assert spelled.is_dir()

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.bind(spelled, label="Mine")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows administrative shares")
def test_bind_refuses_the_admin_share_spelling_of_an_ancestor(
    tmp_path: Path,
) -> None:
    store, profile = _nested_profile(tmp_path)
    local = str(profile.parent)
    spelled = Path(_SEP * 2 + "localhost" + _SEP + local[0] + "$" + local[2:])
    if not spelled.is_dir():
        pytest.skip("the administrative share of this drive is not readable here")

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.bind(spelled, label="Mine")


# The identity tests keep the second name's spelling by swapping the module's
# resolve hook, so they run on every OS without depending on what ``resolve()``
# canonicalises there.


@pytest.mark.parametrize("kind", ["grandparent", "profile", "inside"])
def test_identity_catches_a_second_name_that_resolve_does_not_canonicalise(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import workspace

    _, profile = _nested_profile(tmp_path)
    alias = tmp_path / "alias"
    if kind == "inside":
        (profile / "inner").mkdir()
        _link_dir(alias, profile)
        candidate = alias / "inner"
    else:
        _link_dir(alias, _overlapping(profile, kind))
        candidate = alias
    monkeypatch.setattr(workspace, "_resolve", Path.absolute)

    assert not workspace._lexically_related(candidate, profile)
    assert workspace._overlaps_profile(candidate, profile)


def test_identity_accepts_a_second_name_for_a_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import workspace

    _, profile = _nested_profile(tmp_path)
    sibling = profile.parent / "ws"
    sibling.mkdir()
    alias = tmp_path / "alias"
    _link_dir(alias, sibling)
    monkeypatch.setattr(workspace, "_resolve", Path.absolute)

    assert not workspace._overlaps_profile(alias, profile)


def test_identity_catches_a_case_variant_on_a_case_insensitive_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on a case-insensitive POSIX volume: names compare case-sensitively,
    so only the directory's identity shows the spelling is the profile's parent."""

    import workspace

    _, profile = _nested_profile(tmp_path)
    sibling = profile.parent / "ws"
    sibling.mkdir()
    real = {str(p).upper(): p for p in (sibling, profile, *profile.parents)}
    monkeypatch.setattr(workspace, "_resolve", lambda path: path)
    monkeypatch.setattr(
        workspace, "_stat", lambda path: os.stat(real.get(str(path).upper(), path))
    )
    monkeypatch.setattr(workspace, "_lexical", lambda path: PurePosixPath(str(path)))

    assert workspace._overlaps_profile(Path(str(profile.parent).upper()), profile)
    assert not workspace._overlaps_profile(Path(str(sibling).upper()), profile)


def test_a_candidate_that_cannot_be_examined_counts_as_overlapping(
    tmp_path: Path,
) -> None:
    import workspace

    _, profile = _nested_profile(tmp_path)

    assert workspace._overlaps_profile(tmp_path / "missing", profile)


@pytest.mark.skipif(sys.platform != "win32", reason="case-insensitive paths")
def test_bind_refuses_a_differently_cased_spelling_of_an_ancestor(
    tmp_path: Path,
) -> None:
    store, profile = _nested_profile(tmp_path)
    spelled = Path(str(profile.parent).upper())
    assert spelled.is_dir()

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.bind(spelled, label="Mine")


@pytest.mark.skipif(sys.platform != "win32", reason="case-insensitive paths")
def test_lexical_rule_folds_case_and_compares_whole_names(tmp_path: Path) -> None:
    """Pins the name comparison itself, on paths that need not exist."""

    from workspace import _lexically_related

    profile = tmp_path / "Gone" / "Prof"
    assert _lexically_related(tmp_path / "GONE", profile)
    assert _lexically_related(tmp_path / "gone" / "prof" / "x", profile)
    assert _lexically_related(Path(_LONG + str(tmp_path / "gone")), profile)
    assert not _lexically_related(tmp_path / "gone" / "prof2", profile)
    assert not _lexically_related(tmp_path / "gone" / "pro", profile)


def _poison_binding(profile: Path, workspace_id: str, folder: Path) -> None:
    """Point a stored binding at ``folder``, as a binding made before the
    overlap check existed would."""

    bindings = profile / "device-private" / "workspace-bindings.json"
    data = json.loads(bindings.read_text(encoding="utf-8"))
    data[workspace_id]["canonical_path"] = str(folder)
    bindings.write_text(json.dumps(data), encoding="utf-8")


def _assert_relink_required(call: Any) -> None:
    with pytest.raises(LookupError) as exc:
        call()
    assert getattr(exc.value, "public_code", "") == "workspace_relink_required"


@pytest.mark.parametrize("kind", OVERLAPPING)
def test_a_stored_binding_that_overlaps_the_profile_is_refused_at_use(
    tmp_path: Path, kind: str
) -> None:
    store, profile = _nested_profile(tmp_path)
    sibling = profile.parent / "ws"
    sibling.mkdir()
    ref = store.bind(sibling, label="Docs")
    _poison_binding(profile, ref["id"], _overlapping(profile, kind))

    _assert_relink_required(lambda: store.resolve_path(ref["id"]))
    _assert_relink_required(lambda: store.revalidate(ref["id"]))


def test_a_use_time_refusal_marks_the_reference_for_relink(tmp_path: Path) -> None:
    """The renderer offers Relink only for ``relink_required`` and auto-selects
    only an available workspace, so the refusal must be visible in the list."""

    store, profile = _nested_profile(tmp_path)
    sibling = profile.parent / "ws"
    sibling.mkdir()
    ref = store.bind(sibling, label="Docs")
    _poison_binding(profile, ref["id"], profile.parent)

    def availability() -> str:
        return str(store.list()[0]["availability"])

    _assert_relink_required(lambda: store.resolve_path(ref["id"]))
    assert availability() == "available"  # resolve_path writes nothing

    lease = ProfileMutationLease()
    _assert_relink_required(lambda: store.revalidate(ref["id"], lease=lease))
    assert availability() == "relink_required"
    lease.acquire("backup")  # the revalidate lease was released
    lease.release()
    _assert_relink_required(lambda: store.revalidate(ref["id"]))
    assert availability() == "relink_required"

    with pytest.raises(ValueError, match="overlaps the profile"):
        store.relink(ref["id"], profile.parent.parent)
    assert availability() == "relink_required"

    assert store.relink(ref["id"], sibling)["availability"] == "available"
    assert store.resolve_path(ref["id"]) == sibling.resolve()


def test_a_binding_whose_folder_became_an_ancestor_through_a_link_is_refused(
    tmp_path: Path,
) -> None:
    store, profile = _nested_profile(tmp_path)
    holder = tmp_path / "holder"
    (holder / "b").mkdir(parents=True)
    ref = store.bind(holder / "b", label="Docs")
    # tmp/holder becomes a link to tmp/a, so the stored tmp/holder/b now names
    # tmp/a/b, the profile's parent.
    shutil.rmtree(holder)
    _link_dir(holder, profile.parent.parent)

    _assert_relink_required(lambda: store.resolve_path(ref["id"]))


def test_a_binding_is_refused_once_the_profile_moved_inside_its_folder(
    tmp_path: Path,
) -> None:
    state = ProfileState.open(tmp_path / "profile")
    store = WorkspaceStore(state)
    folder = tmp_path / "ws"
    folder.mkdir()
    ref = store.bind(folder, label="Docs")

    moved = folder / "profile"
    shutil.move(str(state.root), str(moved))
    moved_store = WorkspaceStore(ProfileState.open(moved))

    _assert_relink_required(lambda: moved_store.resolve_path(ref["id"]))


# --- 096: ``workspace.probe`` reports which folders are there now -------------


def _two_folders(tmp_path: Path) -> tuple[ProfileState, WorkspaceStore, list[Path]]:
    state = ProfileState.open(tmp_path / "profile")
    store = WorkspaceStore(state)
    folders = [tmp_path / "first", tmp_path / "second"]
    for folder in folders:
        folder.mkdir()
    return state, store, folders


def _probe(store: WorkspaceStore) -> list[dict[str, Any]]:
    import anyio

    return anyio.run(store.probe)


def test_probe_reports_each_reference_in_list_order_without_path_or_label(
    tmp_path: Path,
) -> None:
    _, store, folders = _two_folders(tmp_path)
    ids = [store.bind(f, label=f"Label {n}")["id"] for n, f in enumerate(folders)]

    probed = _probe(store)

    assert probed == [{"id": ids[0], "present": True}, {"id": ids[1], "present": True}]
    assert [ref["id"] for ref in store.list()] == [entry["id"] for entry in probed]
    blob = json.dumps(probed)
    assert "Label" not in blob
    for folder in folders:
        assert folder.name not in blob


def test_probe_follows_a_folder_renamed_away_and_back(tmp_path: Path) -> None:
    _, store, folders = _two_folders(tmp_path)
    first, second = (store.bind(folder)["id"] for folder in folders)
    away = tmp_path / "away"

    folders[0].rename(away)
    assert _probe(store) == [
        {"id": first, "present": False},
        {"id": second, "present": True},
    ]

    away.rename(folders[0])
    assert _probe(store) == [
        {"id": first, "present": True},
        {"id": second, "present": True},
    ]


def test_probe_reports_absent_for_relink_foreign_and_missing_bindings(
    tmp_path: Path,
) -> None:
    state, store, folders = _two_folders(tmp_path)
    third = tmp_path / "third"
    third.mkdir()
    relink, foreign, missing = (store.bind(f)["id"] for f in (*folders, third))
    store.mark_relink_required(relink)
    bindings = state.root / "device-private" / "workspace-bindings.json"
    data = json.loads(bindings.read_text(encoding="utf-8"))
    data[foreign]["profile_id"] = "another-profile"
    del data[missing]
    bindings.write_text(json.dumps(data), encoding="utf-8")

    # Every folder is still a directory: only the reference decides.
    assert _probe(store) == [
        {"id": relink, "present": False},
        {"id": foreign, "present": False},
        {"id": missing, "present": False},
    ]


def _fingerprint(path: Path) -> tuple[bytes, int]:
    return path.read_bytes(), path.stat().st_mtime_ns


def test_probe_writes_neither_the_profile_nor_the_bindings(tmp_path: Path) -> None:
    state, store, folders = _two_folders(tmp_path)
    for folder in folders:
        store.bind(folder)
    store.mark_relink_required(store.list()[1]["id"])
    folders[0].rename(tmp_path / "away")
    files = [
        state.portable_path(),
        state.root / "device-private" / "workspace-bindings.json",
    ]
    before = [_fingerprint(path) for path in files]

    for _ in range(3):
        _probe(store)

    assert [_fingerprint(path) for path in files] == before
    assert sorted(p.name for p in files[1].parent.iterdir()) == [files[1].name]


@pytest.mark.parametrize("name", ["profile", "bindings"])
def test_probe_reads_a_file_caught_mid_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """On Windows an ``os.replace`` over the file can deny a reader for a moment
    (winerror 5 or 32); the probe reads the whole file once the rename is done."""

    state, store, folders = _two_folders(tmp_path)
    ref = store.bind(folders[0])
    target = {
        "profile": state.portable_path(),
        "bindings": state.root / "device-private" / "workspace-bindings.json",
    }[name]
    real_read_bytes = Path.read_bytes
    denied: list[Path] = []

    def read_bytes(self: Path) -> bytes:
        if self == target and len(denied) < 2:
            denied.append(self)
            exc = PermissionError(13, "Access is denied")
            exc.winerror = 5 if not denied[1:] else 32  # type: ignore[attr-defined]
            raise exc
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    assert _probe(store) == [{"id": ref["id"], "present": True}]
    assert len(denied) == 2


def _bindings_path(state: ProfileState) -> Path:
    return state.root / "device-private" / "workspace-bindings.json"


def _general_error(state: ProfileState) -> dict[str, Any]:
    """The probe's answer through the dispatcher, as the window gets it."""

    import anyio
    from dispatcher import Dispatcher
    from methods.workspace import WorkspaceMethods

    dispatcher = Dispatcher(
        methods=WorkspaceMethods(state, ProfileMutationLease()).handlers()
    )
    dispatcher.state.initialized = True
    frame = json.dumps(
        {"jsonrpc": "2.0", "id": "p", "method": "workspace.probe", "params": {}}
    )
    (answer,) = anyio.run(dispatcher.handle_frame, frame)
    return answer


@pytest.mark.parametrize(
    ("winerror", "attempts"), [(32, 6), (None, 1)], ids=["sharing", "other"]
)
def test_probe_gives_a_general_error_when_a_file_stays_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int | None, attempts: int
) -> None:
    """A sharing denial is retried until the backoff runs out; any other
    ``PermissionError`` is not retried. Either way the request fails with the
    general error, never a ``present`` value."""

    import workspace

    state, store, folders = _two_folders(tmp_path)
    store.bind(folders[0])
    target = _bindings_path(state)
    real_read_bytes = Path.read_bytes
    tries: list[Path] = []

    def read_bytes(self: Path) -> bytes:
        if self == target:
            tries.append(self)
            exc = PermissionError(13, "Access is denied")
            exc.winerror = winerror  # type: ignore[attr-defined]
            raise exc
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(workspace, "_READ_BACKOFF_SECONDS", (0.0,) * 5)

    answer = _general_error(state)

    assert answer["error"]["data"]["category"] == "internal_failure"
    assert len(tries) == attempts


@pytest.mark.parametrize("name", ["profile", "bindings"])
def test_probe_gives_a_general_error_for_a_corrupt_file(
    tmp_path: Path, name: str
) -> None:
    state, store, folders = _two_folders(tmp_path)
    store.bind(folders[0])
    path = state.portable_path() if name == "profile" else _bindings_path(state)
    path.write_text('{"cut off', encoding="utf-8")

    assert _general_error(state)["error"]["data"]["category"] == "internal_failure"


def test_probe_reports_absent_when_the_bindings_file_is_missing(
    tmp_path: Path,
) -> None:
    state, store, folders = _two_folders(tmp_path)
    ref = store.bind(folders[0])
    _bindings_path(state).unlink()

    assert _probe(store) == [{"id": ref["id"], "present": False}]


class _GatedChecks:
    """Stands in for the directory test the probe runs in a worker thread:
    counts calls per path and holds the ones for ``gated`` paths until
    ``release`` is set."""

    def __init__(self, gated: list[Path]) -> None:
        import threading

        self.gated = {str(path.resolve()) for path in gated}
        self.release = threading.Event()
        self.calls: dict[str, int] = {}
        self._lock = threading.Lock()

    def __call__(self, path: str) -> bool:
        with self._lock:
            self.calls[path] = self.calls.get(path, 0) + 1
        if path in self.gated:
            self.release.wait(timeout=30)
        return Path(path).is_dir()

    def count(self, folder: Path) -> int:
        return self.calls.get(str(folder.resolve()), 0)


@pytest.fixture
def gated_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    import workspace

    made: list[_GatedChecks] = []

    def install(gated: list[Path], deadline: float) -> _GatedChecks:
        checks = _GatedChecks(gated)
        made.append(checks)
        monkeypatch.setattr(workspace, "_is_directory", checks)
        monkeypatch.setattr(workspace, "_PRESENCE_DEADLINE_SECONDS", deadline)
        start = workspace._PresenceCheck.__init__

        def start_and_wait(check: Any, path: str) -> None:
            # A check that is not held is waited for here, so the deadline only
            # ever catches a held one, however slow the machine is.
            start(check, path)
            if path not in checks.gated or checks.release.is_set():
                assert check.done.wait(timeout=30)

        monkeypatch.setattr(workspace._PresenceCheck, "__init__", start_and_wait)
        return checks

    yield install
    for checks in made:  # no test leaves a thread waiting behind it
        checks.release.set()


def _until_present(store: WorkspaceStore, index: int) -> list[dict[str, Any]]:
    import time

    for _ in range(500):
        probed = _probe(store)
        if probed[index]["present"]:
            return probed
        time.sleep(0.01)
    raise AssertionError("the folder was never reported present")


def test_a_check_past_its_deadline_is_absent_and_is_not_started_again(
    tmp_path: Path, gated_checks: Any
) -> None:
    """Review I1: a directory test that does not return (an offline share) is
    reported absent at the deadline. Later probes reuse that one test instead of
    starting another thread for the same folder; the other folder is tested
    each time. Once the test has returned, a later probe tests the folder
    again."""

    _, store, folders = _two_folders(tmp_path)
    slow, quick = (store.bind(folder)["id"] for folder in folders)
    checks = gated_checks([folders[0]], deadline=0.1)

    for _ in range(3):
        assert _probe(store) == [
            {"id": slow, "present": False},
            {"id": quick, "present": True},
        ]

    assert checks.count(folders[0]) == 1
    assert checks.count(folders[1]) == 3
    checks.release.set()
    held = store._presence._running[str(folders[0].resolve())]
    assert held.done.wait(timeout=30)
    # The test that was held has returned, so it is not reused.
    assert _probe(store)[0] == {"id": slow, "present": True}
    assert checks.count(folders[0]) == 2


def test_no_new_check_starts_while_too_many_are_past_their_deadline(
    tmp_path: Path, gated_checks: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review I1: threads stuck on folders that never answer are bounded. Once
    ``_MAX_OVERDUE_CHECKS`` tests are past their deadline and still running, a
    folder with no test running is reported absent without starting one."""

    import workspace

    monkeypatch.setattr(workspace, "_MAX_OVERDUE_CHECKS", 2)
    _, store, folders = _two_folders(tmp_path)
    third = tmp_path / "third"
    third.mkdir()
    for folder in (*folders, third):
        store.bind(folder)
    checks = gated_checks([*folders, third], deadline=10)
    # Past the deadline from the moment all three have started, so that starting
    # them slowly cannot make the third one too many.
    monkeypatch.setattr(
        workspace._PresenceCheck,
        "overdue",
        lambda check, now: len(store._presence._running) >= 3,
    )
    assert [entry["present"] for entry in _probe(store)] == [False] * 3
    late = tmp_path / "late"
    late.mkdir()
    store.bind(late)

    assert [entry["present"] for entry in _probe(store)] == [False] * 4

    assert checks.count(late) == 0
    assert [checks.count(folder) for folder in (*folders, third)] == [1, 1, 1]
    checks.release.set()
    assert _until_present(store, 3)[3]["present"] is True


def test_probe_reads_both_files_before_its_first_await(
    tmp_path: Path, gated_checks: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#24: the written condition for answering ``workspace.probe`` beside a
    submit without a lease (``_BESIDE_SUBMIT``, ``WorkspaceStore.probe``)."""

    import asyncio

    import anyio

    state, store, folders = _two_folders(tmp_path)
    store.bind(folders[0])
    checks = gated_checks([folders[0]], deadline=10)
    names = {state.portable_path(): "profile", _bindings_path(state): "bindings"}
    real_read_bytes = Path.read_bytes
    order: list[str] = []

    def read_bytes(self: Path) -> bytes:
        if self in names:
            order.append(names[self])
        return real_read_bytes(self)

    def loop_ran() -> None:
        order.append("await")
        checks.release.set()

    async def probe() -> None:
        # ``loop_ran`` runs only once the probe gives the event loop back.
        asyncio.get_running_loop().call_soon(loop_ran)
        await store.probe()

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    anyio.run(probe)

    assert order == ["profile", "bindings", "await"]


@pytest.mark.anyio
async def test_probes_that_overlap_share_one_check_per_folder(
    tmp_path: Path, gated_checks: Any
) -> None:
    """Review I1: a probe that arrives while another one's directory test is
    still running waits for that test instead of starting a second thread."""

    import anyio

    _, store, folders = _two_folders(tmp_path)
    first, second = (store.bind(folder)["id"] for folder in folders)
    checks = gated_checks([folders[0]], deadline=10)
    answers: list[list[dict[str, Any]]] = []

    async def probe() -> None:
        answers.append(await store.probe())

    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(probe)
            tasks.start_soon(probe)
            while checks.count(folders[0]) == 0:
                await anyio.sleep(0.01)
            await anyio.wait_all_tasks_blocked()
            assert answers == []
            checks.release.set()

    expected = [{"id": first, "present": True}, {"id": second, "present": True}]
    assert answers == [expected, expected]
    assert checks.count(folders[0]) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("owner", [None, "backup", "restore", "workspace"])
async def test_probe_request_needs_no_mutation_id_and_ignores_the_lease(
    tmp_path: Path, owner: str | None
) -> None:
    from methods.workspace import WorkspaceMethods

    state, store, folders = _two_folders(tmp_path)
    ref = store.bind(folders[0])
    lease = ProfileMutationLease()
    if owner is not None:
        lease.acquire(owner, "held-elsewhere")
    methods = WorkspaceMethods(state, lease)

    assert await methods.handlers()["workspace.probe"]({}) == {
        "workspaces": [{"id": ref["id"], "present": True}]
    }
    assert lease.owner == owner


# --- 096: Remove takes the reference out and touches nothing in the folder ---


def test_remove_leaves_every_file_of_the_folder_untouched(tmp_path: Path) -> None:
    """096 FR-009: same bytes and modification time for each file, and the
    folder, its sub-folder and an empty folder are all still there."""

    state, store, _ = _two_folders(tmp_path)
    target = tmp_path / "project"
    (target / "src" / "deep").mkdir(parents=True)
    (target / "empty").mkdir()
    (target / "notes.txt").write_text("first\r\nsecond\n", encoding="utf-8")
    (target / "src" / "main.py").write_bytes(b"print('\xc3\xa9')\n")
    (target / "src" / "deep" / "data.bin").write_bytes(bytes(range(256)))
    ref = store.bind(target, label="project")
    other = store.bind(tmp_path / "first")
    files = sorted(p for p in target.rglob("*") if p.is_file())
    before = {p: _fingerprint(p) for p in files}
    folders = sorted(p for p in target.rglob("*") if p.is_dir())

    store.remove(ref["id"])

    assert target.is_dir()
    assert sorted(p for p in target.rglob("*") if p.is_file()) == files
    assert sorted(p for p in target.rglob("*") if p.is_dir()) == folders
    assert {p: _fingerprint(p) for p in files} == before
    # The reference is gone from the list, the profile and the private bindings;
    # the other folder's reference stays.
    assert [r["id"] for r in store.list()] == [other["id"]]
    bindings = (state.root / "device-private" / "workspace-bindings.json").read_text(
        encoding="utf-8"
    )
    assert ref["id"] not in bindings
    assert ref["id"] not in state.portable_path().read_text(encoding="utf-8")
    assert other["id"] in bindings
