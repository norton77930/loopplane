"""Sweep S2: ArtifactStore reads accept only the store's own reference form, so a
caller-supplied reference cannot reach another session's artifact."""

from __future__ import annotations

from pathlib import Path

import anyio
import pytest

from loopplane.artifacts.store import ArtifactStore
from loopplane.model.content import TextBlock


def _offload(store: ArtifactStore, session_id: str, text: str) -> str:
    async def run() -> str:
        reference, _ = await store.offload(
            session_id=session_id, call_id="c1", outputs=[TextBlock(text=text)]
        )
        return reference

    return anyio.run(run)


def _record_reads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    reads: list[Path] = []
    original_bytes = Path.read_bytes
    original_text = Path.read_text

    def read_bytes(self: Path) -> bytes:
        reads.append(self)
        return original_bytes(self)

    def read_text(self: Path, *args: object, **kwargs: object) -> str:
        reads.append(self)
        return original_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "read_text", read_text)
    return reads


def test_foreign_and_malformed_references_are_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ArtifactStore(tmp_path)
    own = _offload(store, "alice-session", "alice data")
    other = _offload(store, "bob-session", "bob secret")
    candidates = [
        f"..\\..\\bob-session\\artifacts\\{other}",
        f"../../bob-session/artifacts/{other}",
        f"../..\\bob-session/artifacts\\{other}",
        other.upper(),
        own.upper(),
        f"{own}/",
        f" {own}",
        own[:-1],
        own + "0",
        "",
        "never-issued",
    ]
    reads = _record_reads(monkeypatch)
    session_dir = (tmp_path / "alice-session" / "artifacts").resolve()
    for reference in candidates:
        assert store.retrieve("alice-session", reference) is None, reference
        assert store.metadata("alice-session", reference) is None, reference
    outside = [p for p in reads if session_dir not in p.resolve().parents]
    assert outside == []


def test_generated_reference_still_round_trips(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    reference = _offload(store, "s1", "payload")
    assert store.retrieve("s1", reference) == "payload"
    meta = store.metadata("s1", reference)
    assert meta is not None and meta.reference == reference
