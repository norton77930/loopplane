"""The memory store: durable knowledge entries independent of any session
(contracts/memory.md; FR-070, FR-071).
"""

from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from loopplane.long_paths import openable_path, plain_error_paths


class MemoryEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: str = "reference"
    name: str
    description: str
    body: str = ""


_REPLACE_ATTEMPTS = 6


def _replace(source: Path, target: Path) -> None:
    """``os.replace`` that rides out a transient Windows sharing violation: a
    scanner or indexer holding the target open makes the rename fail with
    ``PermissionError`` for a few milliseconds."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.01 * (attempt + 1))


class MemoryStore:
    def __init__(self, base_dir: Path) -> None:
        self._base = base_dir

    def _entry_file(self, filename: str) -> Path:
        return openable_path(self._base / filename)

    @plain_error_paths()
    def scan(self) -> tuple[list[MemoryEntry], list[str]]:
        """Discover entries; a malformed entry is skipped and reported,
        never failing the run (FR-071).
        """
        base = openable_path(self._base)
        if not base.is_dir():
            return [], []
        entries: list[MemoryEntry] = []
        problems: list[str] = []
        for found in sorted(base.glob("*.json")):
            # A file's path can be long where the directory's is not.
            path = self._entry_file(found.name)
            try:
                entries.append(MemoryEntry.model_validate_json(path.read_bytes()))
            except (ValidationError, OSError) as exc:
                problems.append(
                    f"memory entry {path.name} is malformed and was skipped: "
                    f"{type(exc).__name__}"
                )
        return entries, problems

    def list_entries(self) -> list[MemoryEntry]:
        entries, _ = self.scan()
        return entries

    def get(self, name: str) -> MemoryEntry | None:
        for entry in self.list_entries():
            if entry.name == name:
                return entry
        return None

    def write(self, entry: MemoryEntry) -> None:
        """Create or update an entry, idempotent by name; immediately
        visible to subsequent scans.
        """
        path = self._entry_file(self._filename(entry.name))
        # Write beside the target, fsync, then replace: a crash mid-write leaves the
        # previous entry intact (the temp name never matches the `*.json` scan).
        temp = path.with_name(f".{uuid.uuid4().hex[:8]}.tmp")
        with plain_error_paths():
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with temp.open("x", encoding="utf-8") as handle:
                    handle.write(entry.model_dump_json())
                    handle.flush()
                    os.fsync(handle.fileno())
                _replace(temp, path)
            except BaseException:
                temp.unlink(missing_ok=True)
                raise

    @plain_error_paths()
    def delete(self, name: str) -> bool:
        path = self._entry_file(self._filename(name))
        if not path.exists():
            return False
        path.unlink()
        return True

    @staticmethod
    def _filename(name: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)
        suffix = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
        return f"{safe}-{suffix}.json"
