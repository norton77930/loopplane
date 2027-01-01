"""Filesystem checkpoint storage (the default backend): append-only line-oriented JSON
records per session under a host-overridable base directory (research R6, A10).

Appends are flushed before they return (FR-080) and serialized by a per-session lock
(FR-084). Loading skips corrupt lines (FR-083); listing a missing root yields an empty
result (FR-085). Implements the ``CheckpointStore`` Protocol (``base.py``).
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

import anyio

from loopplane.checkpoint.base import (
    SessionSummary,
    new_session_id,
    session_exists_error,
)
from loopplane.checkpoint.records import (
    CheckpointRecord,
    SessionMetaPayload,
    SessionMetaRecord,
    deserialize_record,
    serialize_record,
)
from loopplane.long_paths import openable_path, plain_error_paths

_RECORD_FILE = "records.jsonl"
# Room for what other stores keep in a session's directory: the artifact store uses
# 53 characters. All of it is removed with the session.
_SESSION_ROOM = 100
_REPLACE_ATTEMPTS = 6


def _lines(path: Path) -> list[str]:
    """The lines of a record file. A record ends with ``\\n`` only: ``str.splitlines``
    also splits on U+2028, U+2029 and U+0085, which JSON leaves as they are, so it would
    cut a record whose text holds one.
    """
    return path.read_text("utf-8").split("\n")


def _replace(source: Path, target: Path) -> None:
    """``os.replace`` that rides out a transient Windows sharing violation: a
    scanner or indexer holding the file open makes the rename fail with
    ``PermissionError`` for a few milliseconds."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.01 * (attempt + 1))


class FileCheckpointStore:
    def __init__(self, base_dir: Path) -> None:
        self._base = base_dir
        self._locks: dict[str, anyio.Lock] = {}

    def _record_file(self, session_id: str) -> Path:
        return openable_path(self._base / session_id / _RECORD_FILE)

    def _lock(self, session_id: str) -> anyio.Lock:
        return self._locks.setdefault(session_id, anyio.Lock())

    async def append(self, record: CheckpointRecord) -> None:
        """Append one record and flush before returning (FR-080, FR-084)."""
        line = serialize_record(record)
        async with self._lock(record.session_id):
            path = self._record_file(record.session_id)
            with plain_error_paths():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(line + "\n")
                    handle.flush()

    async def write_new_session(self, records: Sequence[CheckpointRecord]) -> None:
        """Write a whole new session and rename it into place (ADR 0029 D14).

        The temporary file is in the base directory and not in the session's own:
        there the deletion of a session refuses files it does not know. A process that
        ends in between, or a program that holds the file open, can leave it behind.
        Nothing reads it, and it stays until somebody removes it: the id of a fork is
        never used again.
        """
        session_id = new_session_id(records)
        text = "".join(serialize_record(record) + "\n" for record in records)
        async with self._lock(session_id):
            path = self._record_file(session_id)
            with plain_error_paths():
                if path.is_file() and path.stat().st_size > 0:
                    raise session_exists_error()
                openable_path(self._base).mkdir(parents=True, exist_ok=True)
                temp = openable_path(self._base / f".{session_id}.tmp")
                made_directory = False
                try:
                    with temp.open("w", encoding="utf-8", newline="\n") as handle:
                        handle.write(text)
                        handle.flush()
                        os.fsync(handle.fileno())
                    if not path.parent.is_dir():
                        path.parent.mkdir()
                        made_directory = True
                    _replace(temp, path)
                except BaseException:
                    # What stopped the rename can also stop this; the first error
                    # counts.
                    with suppress(OSError):
                        temp.unlink(missing_ok=True)
                    if made_directory:
                        with suppress(OSError):
                            path.parent.rmdir()
                    raise

    @plain_error_paths()
    def load(self, session_id: str) -> tuple[list[CheckpointRecord], list[str]]:
        """Read the record stream in order; corrupt lines are skipped and
        reported, everything else loads (FR-083).
        """
        path = self._record_file(session_id)
        if not path.is_file():
            return [], []
        records: list[CheckpointRecord] = []
        problems: list[str] = []
        for line_number, line in enumerate(_lines(path), start=1):
            if not line.strip():
                continue
            record = deserialize_record(line)
            if record is None:
                problems.append(
                    f"skipped a corrupt checkpoint record at line {line_number}"
                )
            else:
                records.append(record)
        return records, problems

    @plain_error_paths()
    def list_sessions(self) -> list[SessionSummary]:
        """Sessions with identity and recency metadata, newest first
        (FR-085); a missing root is an empty listing, not an error.
        """
        base = openable_path(self._base)
        if not base.is_dir():
            return []
        summaries: list[SessionSummary] = []
        for directory in sorted(base.iterdir()):
            path = self._record_file(directory.name)
            if not path.is_file():
                continue
            meta = self._read_meta(path)
            if meta is None:
                continue
            last_active = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            summaries.append(
                SessionSummary(
                    session_id=directory.name,
                    label=meta.payload.label,
                    created_at=meta.payload.created_at,
                    last_active_at=last_active,
                    principal_id=meta.payload.principal_id,
                    model=meta.payload.model,
                    starred=meta.payload.starred,
                    forked_from_session_id=meta.payload.forked_from_session_id,
                    forked_from_sequence=meta.payload.forked_from_sequence,
                    context_id=meta.payload.context_id,
                    context_name=meta.payload.context_name,
                    context_workspace_label=meta.payload.context_workspace_label,
                    context_status=meta.payload.context_status,
                )
            )
        return sorted(
            summaries, key=lambda summary: summary.last_active_at, reverse=True
        )

    async def create_session_metadata(
        self,
        session_id: str,
        *,
        created_at: datetime,
        label: str | None = None,
        principal_id: str | None = None,
        model: str | None = None,
        forked_from_session_id: str | None = None,
        forked_from_sequence: int | None = None,
    ) -> None:
        records, _ = self.load(session_id)
        if records:
            return
        await self.append(
            SessionMetaRecord(
                session_id=session_id,
                sequence=1,
                recorded_at=datetime.now(UTC),
                payload=SessionMetaPayload(
                    created_at=created_at,
                    label=label,
                    principal_id=principal_id,
                    model=model,
                    forked_from_session_id=forked_from_session_id,
                    forked_from_sequence=forked_from_sequence,
                ),
            )
        )

    async def update_session_metadata(
        self,
        session_id: str,
        *,
        label: str | None = None,
        model: str | None = None,
        starred: bool | None = None,
        forked_from_session_id: str | None = None,
        forked_from_sequence: int | None = None,
        context_id: str | None = None,
        context_name: str | None = None,
        context_workspace_label: str | None = None,
        context_status: str | None = None,
    ) -> None:
        records, _ = self.load(session_id)
        original = self._latest_meta(records)
        if original is None:
            return
        payload = original.payload
        next_sequence = max((r.sequence for r in records), default=-1) + 1
        await self.append(
            SessionMetaRecord(
                session_id=session_id,
                sequence=next_sequence,
                recorded_at=datetime.now(UTC),
                payload=SessionMetaPayload(
                    created_at=payload.created_at,
                    label=payload.label if label is None else label,
                    principal_id=payload.principal_id,
                    model=payload.model if model is None else model,
                    starred=payload.starred if starred is None else starred,
                    forked_from_session_id=(
                        payload.forked_from_session_id
                        if forked_from_session_id is None
                        else forked_from_session_id
                    ),
                    forked_from_sequence=(
                        payload.forked_from_sequence
                        if forked_from_sequence is None
                        else forked_from_sequence
                    ),
                    context_id=payload.context_id if context_id is None else context_id,
                    context_name=(
                        payload.context_name if context_name is None else context_name
                    ),
                    context_workspace_label=(
                        payload.context_workspace_label
                        if context_workspace_label is None
                        else context_workspace_label
                    ),
                    context_status=(
                        payload.context_status
                        if context_status is None
                        else context_status
                    ),
                ),
            )
        )

    async def set_title(self, session_id: str, title: str) -> None:
        """Append a fresh session-meta carrying the new title (030); latest
        wins. A no-op on an unknown session."""
        await self.update_session_metadata(session_id, label=title)

    @plain_error_paths()
    def delete_session(self, session_id: str) -> None:
        """Remove the session's directory; idempotent if absent (030)."""
        # Joined like the record file, so the system reads the session id the same way.
        directory = openable_path(
            self._base / session_id / _RECORD_FILE, room=_SESSION_ROOM
        ).parent
        if directory.is_dir():
            shutil.rmtree(directory)

    @staticmethod
    def _read_meta(path: Path) -> SessionMetaRecord | None:
        # The LATEST session-meta wins, so a rename (an appended meta) shows in
        # the listing (030); rebuild already applies the same last-wins rule.
        found: SessionMetaRecord | None = None
        for line in _lines(path):
            record = deserialize_record(line)
            if isinstance(record, SessionMetaRecord):
                found = record
        return found

    @staticmethod
    def _latest_meta(records: list[CheckpointRecord]) -> SessionMetaRecord | None:
        found: SessionMetaRecord | None = None
        for record in records:
            if isinstance(record, SessionMetaRecord):
                found = record
        return found
