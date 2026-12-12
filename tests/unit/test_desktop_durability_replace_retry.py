"""Durable restore renames survive a brief Windows sharing denial (#101).

On Windows an on-access scanner can refuse a just-written file or directory for
a few milliseconds (winerror 5, sometimes 32) although nothing in this process
holds it. The durability renames — the control-file ``_durable_replace`` and the
``MoveFileExW`` write-through move of a candidate generation — retry those two
errors with the bounded policy of ``atomic_replace``; every other failure, or a
denial that outlasts the attempts, still reaches the caller unchanged.
"""

from __future__ import annotations

import errno
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

SIDECAR = Path(__file__).resolve().parents[2] / "apps" / "desktop" / "sidecar"
if str(SIDECAR) not in sys.path:
    sys.path.insert(0, str(SIDECAR))

import atomic_replace  # noqa: E402
import durability  # noqa: E402

_REAL_REPLACE = os.replace
_WINDOWS_ONLY = pytest.mark.skipif(
    sys.platform != "win32", reason="MoveFileExW is the Windows publication move"
)


def _sharing_denial(winerror: int = 5) -> PermissionError:
    exc = PermissionError(errno.EACCES, "Access is denied")
    exc.winerror = winerror  # type: ignore[misc]
    return exc


class _FlakyReplace:
    def __init__(self, fail_times: int, make: Callable[[], OSError]) -> None:
        self.fail_times = fail_times
        self.make = make
        self.calls = 0
        self.raised: list[OSError] = []

    def __call__(
        self, src: str | os.PathLike[str], dst: str | os.PathLike[str]
    ) -> None:
        self.calls += 1
        if self.calls <= self.fail_times:
            exc = self.make()
            self.raised.append(exc)
            raise exc
        _REAL_REPLACE(src, dst)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record waits instead of sleeping; run the Windows policy on every OS."""
    recorded: list[float] = []
    monkeypatch.setattr(time, "sleep", recorded.append)
    monkeypatch.setattr(atomic_replace, "_RETRY_SHARING_DENIALS", True)
    return recorded


def _leftover_temps(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".tmp"))


def test_durable_replace_retries_a_brief_sharing_denial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    target = tmp_path / "active-generation.json"
    target.write_bytes(b"old\n")
    flaky = _FlakyReplace(2, lambda: _sharing_denial(32))
    monkeypatch.setattr(os, "replace", flaky)

    durability._durable_replace(target, b"new\n")

    assert flaky.calls == 3
    assert target.read_bytes() == b"new\n"
    assert _leftover_temps(tmp_path) == []


@pytest.mark.parametrize(
    "make",
    [
        lambda: _sharing_denial(5),
        lambda: OSError(errno.ENOSPC, "No space left on device"),
    ],
    ids=["persistent-denial", "enospc"],
)
def test_durable_replace_failure_keeps_the_old_file_and_raises_the_first_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    make: Callable[[], OSError],
) -> None:
    target = tmp_path / "active-generation.json"
    target.write_bytes(b"old\n")
    flaky = _FlakyReplace(10_000, make)
    monkeypatch.setattr(os, "replace", flaky)

    with pytest.raises(OSError) as exc:
        durability._durable_replace(target, b"new\n")

    assert exc.value is flaky.raised[0]
    if getattr(exc.value, "winerror", None) == 5:
        assert 1 < flaky.calls <= 10
        assert sum(sleeps) < 0.5
    else:
        assert flaky.calls == 1
        assert sleeps == []
    assert target.read_bytes() == b"old\n"
    assert _leftover_temps(tmp_path) == []


class _FakeKernel32:
    """``MoveFileExW`` that fails with the queued Win32 codes, then moves."""

    def __init__(self, codes: list[int]) -> None:
        self.codes = list(codes)
        self.calls: list[tuple[str, str, int]] = []

    def MoveFileExW(self, source: str, destination: str, flags: int) -> int:  # noqa: N802
        import ctypes

        self.calls.append((source, destination, flags))
        if self.codes:
            ctypes.set_last_error(self.codes.pop(0))
            return 0
        os.rename(source, destination)
        return 1


def _fake_kernel32(monkeypatch: pytest.MonkeyPatch, codes: list[int]) -> _FakeKernel32:
    fake = _FakeKernel32(codes)
    monkeypatch.setattr(durability, "_windows_kernel32", lambda: fake)
    return fake


def _staged(tmp_path: Path) -> tuple[Path, Path]:
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "marker").write_text("staged", encoding="utf-8")
    return staging, tmp_path / "candidate"


@_WINDOWS_ONLY
@pytest.mark.parametrize("codes", [[5, 5], [32], [5, 32, 5]])
def test_write_through_move_retries_a_brief_sharing_denial(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    codes: list[int],
) -> None:
    staging, candidate = _staged(tmp_path)
    fake = _fake_kernel32(monkeypatch, codes)

    durability._windows_move_write_through(staging, candidate)

    assert len(fake.calls) == len(codes) + 1
    assert {call for call in fake.calls} == {(str(staging), str(candidate), 0x8)}
    assert not staging.exists()
    assert (candidate / "marker").read_text(encoding="utf-8") == "staged"


@_WINDOWS_ONLY
def test_write_through_move_gives_up_on_a_persistent_denial_with_the_first_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    staging, candidate = _staged(tmp_path)
    fake = _fake_kernel32(monkeypatch, [32] + [5] * 10_000)

    with pytest.raises(PermissionError) as exc:
        durability._windows_move_write_through(staging, candidate)

    assert exc.value.winerror == 32
    assert 1 < len(fake.calls) <= 10
    assert sum(sleeps) < 0.5
    assert staging.is_dir() and not candidate.exists()


@_WINDOWS_ONLY
@pytest.mark.parametrize(
    ("codes", "expected"),
    [([183], 183), ([2], 2), ([5, 183], 183)],
    ids=["already-exists", "not-found", "denial-then-other"],
)
def test_write_through_move_raises_other_errors_at_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    codes: list[int],
    expected: int,
) -> None:
    staging, candidate = _staged(tmp_path)
    fake = _fake_kernel32(monkeypatch, codes + [5] * 10_000)

    with pytest.raises(OSError) as exc:
        durability._windows_move_write_through(staging, candidate)

    assert exc.value.winerror == expected
    assert len(fake.calls) == len(codes)
    assert len(sleeps) == len(codes) - 1
    assert staging.is_dir() and not candidate.exists()


@_WINDOWS_ONLY
def test_windows_publication_boundaries_fire_once_across_a_retried_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    staging, candidate = _staged(tmp_path)
    fake = _fake_kernel32(monkeypatch, [5, 5])
    monkeypatch.setattr(durability, "_windows_supported_local_volume", lambda _p: True)
    monkeypatch.setattr(durability, "_fsync_regular_tree", lambda _p: None)
    monkeypatch.setattr(
        durability, "_require_valid_candidate_inventory", lambda _p: None
    )

    class _Recorder:
        def __init__(self) -> None:
            self.seen: list[str] = []

        def hit(self, boundary: str) -> None:
            self.seen.append(boundary)

    manager: Any = _Recorder()
    durability._publish_candidate_windows(staging, candidate, manager)

    assert len(fake.calls) == 3
    assert manager.seen == [
        "windows.supported_local_ntfs_refs_check",
        "windows.regular_file_flush_file_buffers",
        "windows.same_volume_write_through_move",
        "windows.post_move_reopen_validation",
        "windows.process_crash_acknowledgement_boundary",
    ]
