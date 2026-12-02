"""The atomic-write temp file must never be longer than its target, so an entry
whose path fit before the atomic-write change still saves."""

from __future__ import annotations

import os
from pathlib import Path

from loopplane.memory.store import MemoryEntry, MemoryStore

# Windows MAX_PATH counts the terminating NUL: 259 characters is the longest path.
_LONGEST_PATH = 259
_LONGEST_COMPONENT = 255
# MemoryStore names a file "<name>-<8 hex>.json".
_FILENAME_OVERHEAD = len("-12345678.json")


def test_memory_entry_at_the_longest_saveable_path_still_saves(
    tmp_path: Path,
) -> None:
    base = tmp_path / "m"
    longest_name = min(_LONGEST_PATH - len(str(base)) - 1, _LONGEST_COMPONENT)
    name = "a" * (longest_name - _FILENAME_OVERHEAD)
    store = MemoryStore(base)
    entry = MemoryEntry(name=name, description="d", body="b")

    store.write(entry)

    [written] = base.iterdir()
    assert len(written.name) == longest_name
    assert store.get(name) == entry


def test_memory_entry_at_the_longest_file_name_still_saves(tmp_path: Path) -> None:
    # A verbatim (\\?\) path lifts Windows MAX_PATH so only the 255-character
    # component limit applies, as it does on POSIX.
    base = tmp_path / "m"
    if os.name == "nt":
        base = Path("\\\\?\\" + str(base))
    name = "a" * (_LONGEST_COMPONENT - _FILENAME_OVERHEAD)
    store = MemoryStore(base)
    entry = MemoryEntry(name=name, description="d", body="b")

    store.write(entry)

    [written] = base.iterdir()
    assert len(written.name) == _LONGEST_COMPONENT
    assert store.get(name) == entry
