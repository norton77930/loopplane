"""Profile and workspace-binding saves survive a brief Windows sharing denial.

On Windows an on-access scanner can hold a just-read destination open without
delete sharing for a few milliseconds, so ``os.replace`` fails with
``PermissionError`` (winerror 5 or 32). The two save sites retry that rename a
bounded number of times; every other failure, or a denial that outlasts the
bounded attempts, still reaches the caller with the previous file intact and no
temp file left behind.
"""

from __future__ import annotations

import errno
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
sys.path.insert(0, str(SIDECAR))

from profile import ProfileState  # noqa: E402

import atomic_replace  # noqa: E402
from workspace import WorkspaceStore  # noqa: E402

_REAL_REPLACE = os.replace


def _sharing_denial(winerror: int = 5) -> PermissionError:
    exc = PermissionError(errno.EACCES, "Access is denied")
    exc.winerror = winerror  # type: ignore[misc]
    return exc


class _FlakyReplace:
    def __init__(self, fail_times: int, make: Callable[[], OSError]) -> None:
        self.fail_times = fail_times
        self.make = make
        self.calls: list[tuple[Path, Path]] = []
        self.raised: list[OSError] = []

    def __call__(
        self, src: str | os.PathLike[str], dst: str | os.PathLike[str]
    ) -> None:
        self.calls.append((Path(src), Path(dst)))
        if len(self.calls) <= self.fail_times:
            exc = self.make()
            self.raised.append(exc)
            raise exc
        _REAL_REPLACE(src, dst)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record waits instead of sleeping; run the Windows path on every OS."""
    recorded: list[float] = []
    monkeypatch.setattr(time, "sleep", recorded.append)
    monkeypatch.setattr(atomic_replace, "_RETRY_SHARING_DENIALS", True)
    return recorded


def _leftover_temps(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".tmp"))


def _profile(tmp_path: Path) -> ProfileState:
    return ProfileState.open(tmp_path / "profile")


def test_profile_save_retries_a_brief_sharing_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    state = _profile(tmp_path)
    state.save_portable({"preferences": {"theme": "old"}})
    flaky = _FlakyReplace(2, _sharing_denial)
    monkeypatch.setattr(os, "replace", flaky)

    state.save_portable({"preferences": {"theme": "new"}})

    assert len(flaky.calls) == 3
    assert state.load_portable()["preferences"] == {"theme": "new"}
    assert _leftover_temps(state.portable_path().parent) == []


def test_bindings_save_retries_a_brief_sharing_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    store = WorkspaceStore(_profile(tmp_path))
    store._save_bindings({"w1": {"canonical_path": "old"}})
    flaky = _FlakyReplace(1, lambda: _sharing_denial(32))
    monkeypatch.setattr(os, "replace", flaky)

    store._save_bindings({"w1": {"canonical_path": "new"}})

    assert len(flaky.calls) == 2
    assert store._load_bindings() == {"w1": {"canonical_path": "new"}}
    assert _leftover_temps(store._bindings_path.parent) == []


def test_profile_save_gives_up_with_the_original_error_and_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    state = _profile(tmp_path)
    state.save_portable({"preferences": {"theme": "old"}})
    before = state.portable_path().read_bytes()
    flaky = _FlakyReplace(10_000, _sharing_denial)
    monkeypatch.setattr(os, "replace", flaky)

    with pytest.raises(PermissionError) as exc:
        state.save_portable({"preferences": {"theme": "new"}})

    assert exc.value is flaky.raised[0]
    assert 1 < len(flaky.calls) <= 10
    assert sum(sleeps) < 0.5
    assert state.portable_path().read_bytes() == before
    assert _leftover_temps(state.portable_path().parent) == []


def test_bindings_save_gives_up_with_the_original_error_and_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    store = WorkspaceStore(_profile(tmp_path))
    store._save_bindings({"w1": {"canonical_path": "old"}})
    before = store._bindings_path.read_bytes()
    flaky = _FlakyReplace(10_000, _sharing_denial)
    monkeypatch.setattr(os, "replace", flaky)

    with pytest.raises(PermissionError) as exc:
        store._save_bindings({"w1": {"canonical_path": "new"}})

    assert exc.value is flaky.raised[0]
    assert 1 < len(flaky.calls) <= 10
    assert sum(sleeps) < 0.5
    assert store._bindings_path.read_bytes() == before
    assert _leftover_temps(store._bindings_path.parent) == []


@pytest.mark.parametrize(
    "make",
    [
        lambda: OSError(errno.ENOSPC, "No space left on device"),
        lambda: PermissionError(errno.EACCES, "Permission denied"),
        lambda: _sharing_denial(1224),
    ],
    ids=["enospc", "posix-eacces", "other-winerror"],
)
def test_other_rename_failures_are_not_retried(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    make: Callable[[], OSError],
) -> None:
    store = WorkspaceStore(_profile(tmp_path))
    store._save_bindings({"w1": {"canonical_path": "old"}})
    before = store._bindings_path.read_bytes()
    flaky = _FlakyReplace(10_000, make)
    monkeypatch.setattr(os, "replace", flaky)

    with pytest.raises(OSError) as exc:
        store._save_bindings({"w1": {"canonical_path": "new"}})

    assert exc.value is flaky.raised[0]
    assert len(flaky.calls) == 1
    assert sleeps == []
    assert store._bindings_path.read_bytes() == before
    assert _leftover_temps(store._bindings_path.parent) == []


def test_bindings_saves_use_a_fresh_temp_name_each_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = WorkspaceStore(_profile(tmp_path))
    flaky = _FlakyReplace(0, _sharing_denial)
    monkeypatch.setattr(os, "replace", flaky)

    store._save_bindings({"w1": {}})
    store._save_bindings({"w2": {}})

    first, second = (src for src, _ in flaky.calls)
    assert first != second
    assert first.parent == store._bindings_path.parent
    assert first.name.endswith(".tmp")
    assert json.loads(store._bindings_path.read_text(encoding="utf-8")) == {"w2": {}}


def test_posix_rename_is_a_plain_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    monkeypatch.setattr(atomic_replace, "_RETRY_SHARING_DENIALS", False)
    state = _profile(tmp_path)
    state.save_portable({"preferences": {"theme": "old"}})
    flaky = _FlakyReplace(1, _sharing_denial)
    monkeypatch.setattr(os, "replace", flaky)

    with pytest.raises(PermissionError) as exc:
        state.save_portable({"preferences": {"theme": "new"}})

    assert exc.value is flaky.raised[0]
    assert len(flaky.calls) == 1
    assert sleeps == []
    assert state.load_portable()["preferences"] == {"theme": "old"}
    assert _leftover_temps(state.portable_path().parent) == []
