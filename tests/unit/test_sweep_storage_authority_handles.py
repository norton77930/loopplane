"""A failing ancestor-directory open must close every handle already opened."""

from __future__ import annotations

from pathlib import Path

import pytest

from loopplane.host import storage_authority
from loopplane.host.storage_authority import (
    DesktopStorageAuthorityFactory,
    _DirectoryIdentity,
)


def test_second_open_failure_closes_the_first_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = tmp_path / "profile", tmp_path / "profile" / "storage"
    closed: list[int] = []

    def fake_open(path: Path) -> int:
        if path == second:
            raise OSError("cannot open")
        return 101

    monkeypatch.setattr(storage_authority, "_windows_open_directory", fake_open)
    monkeypatch.setattr(storage_authority, "_windows_close_handle", closed.append)
    factory = DesktopStorageAuthorityFactory(tmp_path)

    with pytest.raises(OSError, match="cannot open"):
        factory._acquire_windows_ancestors(
            (first, second),
            (_DirectoryIdentity(1, 1), _DirectoryIdentity(1, 2)),
        )

    assert closed == [101]
    assert factory._windows_ancestor_handles == []
    assert factory._windows_ancestor_users == 0
