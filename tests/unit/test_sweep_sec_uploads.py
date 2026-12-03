"""Sweep S5: UploadStore.info rejects every reference UploadStore.read rejects,
through one shared validation that accepts only the alphabet ``save`` issues."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from loopplane.webapi import uploads
from loopplane.webapi.uploads import UploadStore

_REJECTED = (
    "",
    ".",
    "..",
    ".hidden",
    "../outside",
    "..\\outside",
    "sub/ref",
    "sub\\ref",
    "/abs",
    "\\abs",
    # Outside the generator's alphabet (A-Za-z0-9 _ -): drive-relative and
    # stream syntax, sidecar names, and names Windows silently trims.
    "C:x",
    "x:y",
    "ref:stream",
    "name.meta.json",
    "trailing.",
    "trailing ",
    "１２３",  # fullwidth digits
)


def test_info_rejects_what_read_rejects(tmp_path: Path) -> None:
    root = tmp_path / "store"
    store = UploadStore(root)
    # A readable target outside the store, plus sidecars that a joined path
    # would find for the traversal candidates.
    (tmp_path / "outside").write_bytes(b"x")
    (tmp_path / "outside.meta.json").write_text(
        '{"name": "n", "owner": "mallory", "size": 1}', encoding="utf-8"
    )
    (root / ".hidden.meta.json").write_text(
        '{"name": "n", "owner": "mallory", "size": 1}', encoding="utf-8"
    )
    # Targets inside the root that only an off-alphabet reference reaches: a
    # sidecar read as a blob, Windows' trailing dot/space trimming, and a
    # non-ASCII name.
    (root / "name.meta.json").write_bytes(b"x")
    (root / "trailing").write_bytes(b"x")
    (root / "trailing.meta.json").write_text(
        '{"name": "n", "owner": "mallory", "size": 1}', encoding="utf-8"
    )
    (root / "１２３").write_bytes(b"x")
    (root / "１２３.meta.json").write_text(
        '{"name": "n", "owner": "mallory", "size": 1}', encoding="utf-8"
    )
    for reference in _REJECTED:
        assert store.read(reference) is None, repr(reference)
        assert store.info(reference) is None, repr(reference)


@pytest.mark.skipif(
    sys.platform != "win32", reason="drive-relative paths exist only on Windows"
)
def test_drive_relative_reference_stays_in_a_relative_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "secret.txt").write_bytes(b"outside")
    (tmp_path / "secret.meta.json").write_text(
        '{"name": "n", "owner": "mallory", "size": 7}', encoding="utf-8"
    )
    store = UploadStore(Path("store"))
    drive = os.path.splitdrive(os.getcwd())[0]
    assert drive  # e.g. "C:"; "C:secret.txt" resolves against the cwd, not the root
    assert store.read(f"{drive}secret.txt") is None
    assert store.info(f"{drive}secret") is None


def test_one_shared_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = UploadStore(tmp_path)
    stored = store.save("alice", "notes.txt", b"hello")
    monkeypatch.setattr(uploads, "_valid_reference", lambda reference: False)
    assert store.read(stored.reference) is None
    assert store.info(stored.reference) is None


def test_stored_upload_still_resolves(tmp_path: Path) -> None:
    store = UploadStore(tmp_path)
    # Several saves, so references containing "-" and "_" are exercised too.
    for _ in range(32):
        stored = store.save("alice", "notes.txt", b"hello")
        assert store.read(stored.reference) == b"hello", stored.reference
        info = store.info(stored.reference)
        assert info is not None and info.owner == "alice" and info.size == 5
