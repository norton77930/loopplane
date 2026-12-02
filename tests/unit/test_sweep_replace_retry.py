"""The atomic replace rides out a transient Windows sharing violation (a scanner
holding the target open) instead of failing the write, and still gives up on a
persistent one."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from loopplane.host import capability_store
from loopplane.host.capability_store import (
    CapabilitySettingsStore,
    CapabilityStoreUnavailable,
)
from loopplane.memory import MemoryEntry
from loopplane.memory import store as memory_store
from loopplane.memory.store import MemoryStore


def _flaky_replace(monkeypatch: pytest.MonkeyPatch, failures: int) -> list[int]:
    real = os.replace
    calls = [0]

    def replace(source: object, target: object) -> None:
        calls[0] += 1
        if calls[0] <= failures:
            raise PermissionError(13, "Access is denied")
        real(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(memory_store.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(capability_store.time, "sleep", lambda _seconds: None)
    return calls


def test_memory_write_survives_a_transient_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MemoryStore(tmp_path)
    store.write(MemoryEntry(name="note", description="first"))
    calls = _flaky_replace(monkeypatch, failures=2)

    store.write(MemoryEntry(name="note", description="second"))

    assert calls[0] == 3
    entry = store.get("note")
    assert entry is not None and entry.description == "second"
    assert list(tmp_path.glob("*.tmp")) == []


def test_memory_write_gives_up_on_a_persistent_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = MemoryStore(tmp_path)
    store.write(MemoryEntry(name="note", description="first"))
    _flaky_replace(monkeypatch, failures=1_000)

    with pytest.raises(PermissionError):
        store.write(MemoryEntry(name="note", description="second"))

    entry = store.get("note")
    assert entry is not None and entry.description == "first"
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_capability_settings_survive_a_transient_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = CapabilitySettingsStore(tmp_path)
    store.update("owner", lambda state: state.memory.__setitem__("a", {"v": 1}))
    calls = _flaky_replace(monkeypatch, failures=2)

    store.update("owner", lambda state: state.memory.__setitem__("b", {"v": 2}))

    assert calls[0] == 3
    assert set(store.load("owner").memory) == {"a", "b"}


def test_capability_settings_report_a_persistent_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = CapabilitySettingsStore(tmp_path)
    store.update("owner", lambda state: state.memory.__setitem__("a", {"v": 1}))
    _flaky_replace(monkeypatch, failures=1_000)

    with pytest.raises(CapabilityStoreUnavailable):
        store.update("owner", lambda state: state.memory.__setitem__("b", {"v": 2}))

    assert set(store.load("owner").memory) == {"a"}
