"""SQLite checkpoint storage (optional backend): the same append-only session
records in a local SQLite database, selected via
``StorageConfig(checkpoint_backend="sqlite")``.

Standard-library ``sqlite3`` only — no new dependency, fully offline. It **reuses**
the ``records.py`` encoding (``serialize_record`` / ``deserialize_record`` /
``SessionMetaRecord``) so both backends share one record format and one
corrupt-record story (FR-083 parity). Appends commit before returning (FR-080) and
are serialized per session (FR-084).

Unlike the filesystem backend, ``SessionSummary.last_active_at`` derives from the
session's latest ``recorded_at`` (SQLite has no per-session file mtime); it still
represents most-recent activity (contracts/checkpoint-store.md). Implements the
``CheckpointStore`` Protocol (``base.py``).

Every operation opens and closes its own connection. ``keep_open=True`` (ADR 0027,
for a host with a storage authority, but not its child hosts) keeps one connection in
write-ahead mode instead, until ``close``. A commit then waits for the disk only when
another file depends on it, so a power failure can lose the newest records of a
session. This mode needs one process, and one thread for all operations.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from itertools import groupby
from operator import itemgetter
from pathlib import Path

import anyio

from loopplane.checkpoint.base import (
    SessionSummary,
    new_session_id,
    session_exists_error,
)
from loopplane.checkpoint.records import (
    CheckpointRecord,
    ReplacementDecisionRecord,
    SessionMetaPayload,
    SessionMetaRecord,
    ToolResultRecord,
    deserialize_record,
    serialize_record,
)
from loopplane.long_paths import openable_path, plain_error_paths

# The longest name SQLite puts beside a database is the database's name and this.
_SIDE_SUFFIX = "-journal"
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS records ("
    "session_id TEXT NOT NULL, "
    "sequence INTEGER NOT NULL, "
    "recorded_at TEXT NOT NULL, "
    "data TEXT NOT NULL, "
    "PRIMARY KEY (session_id, sequence))"
)
_SCHEMA_COLUMNS = [
    (0, "session_id", "TEXT", 1, None, 1),
    (1, "sequence", "INTEGER", 1, None, 2),
    (2, "recorded_at", "TEXT", 1, None, 0),
    (3, "data", "TEXT", 1, None, 0),
]
_SCHEMA_OBJECTS = [
    (
        "table",
        "records",
        "records",
        "CREATE TABLE records ("
        "session_id TEXT NOT NULL, "
        "sequence INTEGER NOT NULL, "
        "recorded_at TEXT NOT NULL, "
        "data TEXT NOT NULL, "
        "PRIMARY KEY (session_id, sequence))",
    )
]


def validate_sqlite_checkpoint_schema(connection: sqlite3.Connection) -> None:
    """Require the exact non-executable serving schema and records table."""

    objects = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name, tbl_name"
    ).fetchall()
    if objects != _SCHEMA_OBJECTS or (
        connection.execute("PRAGMA table_info(records)").fetchall() != _SCHEMA_COLUMNS
    ):
        raise sqlite3.DatabaseError("incompatible checkpoint schema")


def _switch_to_wal(connection: sqlite3.Connection) -> bool:
    """Whether the file is in write-ahead mode now; not every file system can."""

    try:
        return connection.execute("PRAGMA journal_mode=WAL").fetchall() == [("wal",)]
    except sqlite3.Error:
        return False


def _another_file_depends_on(record: CheckpointRecord) -> bool:
    """A project list names sessions, and a stored result belongs to its record.

    Start-up refuses a profile whose project list names a session that is gone.
    """

    return isinstance(record, (SessionMetaRecord, ReplacementDecisionRecord)) or (
        isinstance(record, ToolResultRecord)
        and record.payload.block.artifact_reference is not None
    )


class SqliteCheckpointStore:
    def __init__(
        self,
        db_path: Path,
        *,
        validate_root: Callable[[], None] | None = None,
        keep_open: bool = False,
    ) -> None:
        self._db_path = db_path
        self._validate_root = validate_root
        self._keep_open = keep_open
        self._kept: sqlite3.Connection | None = None
        self._kept_is_wal = False
        self._locks: dict[str, anyio.Lock] = {}

    def _lock(self, session_id: str) -> anyio.Lock:
        return self._locks.setdefault(session_id, anyio.Lock())

    def _require_root(self) -> None:
        if self._validate_root is not None:
            self._validate_root()

    def _database(self) -> Path:
        # Who validates the root also handles the database by its usual path (the
        # desktop app), so it must not be written where that fails.
        if self._validate_root is not None:
            return self._db_path
        return openable_path(self._db_path, room=len(_SIDE_SUFFIX))

    @plain_error_paths()
    def _connect(self) -> sqlite3.Connection:
        self._require_root()
        path = self._database()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._require_root()
        connection = sqlite3.connect(path)
        try:
            self._require_root()
            connection.execute(_SCHEMA)
            validate_sqlite_checkpoint_schema(connection)
            return connection
        except Exception:
            connection.close()
            raise

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """The connection for one operation, which ends with it unless it is kept.

        After a failure a kept connection is rolled back and closed too, so that it
        holds no lock; the next operation opens a new one.
        """

        if not self._keep_open:
            connection = self._connect()
            try:
                yield connection
            finally:
                connection.close()
            return
        if self._kept is None:
            connection = self._connect()
            try:
                self._kept_is_wal = _switch_to_wal(connection)
            except BaseException:
                connection.close()
                raise
            self._kept = connection
        else:
            self._require_root()
        try:
            yield self._kept
        except BaseException:
            self._drop_kept()
            raise

    def _drop_kept(self) -> None:
        if self._kept is not None:
            with suppress(sqlite3.Error):
                self._kept.rollback()
            self._kept.close()
            self._kept = None

    def _commit_waits(self, connection: sqlite3.Connection, wait: bool) -> None:
        """Say before a write whether its commit waits for the disk.

        SQLite refuses this inside a transaction. Without WAL every commit waits.
        """

        if self._keep_open:
            level = "FULL" if wait or not self._kept_is_wal else "NORMAL"
            connection.execute(f"PRAGMA synchronous={level}")

    @plain_error_paths()
    def _has_database(self) -> bool:
        self._require_root()
        return self._kept is not None or self._database().is_file()

    def close(self) -> None:
        """Release a kept connection and leave one ordinary database file.

        Can be repeated, and a later operation opens the file again. When only the
        switch back to the old mode fails, the file is closed all the same: the next
        start of the app finishes it.
        """

        if self._kept is None:
            return
        with suppress(Exception):
            self._require_root()
            self._kept.execute("PRAGMA synchronous=FULL")
            self._kept.execute("PRAGMA journal_mode=DELETE").fetchall()
        self._kept.close()
        self._kept = None

    def initialize(self) -> None:
        """Create and validate the empty SQLite schema without appending a record."""

        with self._connection() as connection:
            connection.commit()

    async def append(self, record: CheckpointRecord) -> None:
        """Insert one record and commit before returning (FR-080, FR-084)."""
        line = serialize_record(record)
        async with self._lock(record.session_id):
            with self._connection() as connection:
                self._commit_waits(connection, _another_file_depends_on(record))
                connection.execute(
                    "INSERT INTO records(session_id, sequence, recorded_at, data) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        record.session_id,
                        record.sequence,
                        record.recorded_at.isoformat(),
                        line,
                    ),
                )
                connection.commit()

    async def write_new_session(self, records: Sequence[CheckpointRecord]) -> None:
        """Insert a whole new session in one transaction (ADR 0029 D14)."""
        session_id = new_session_id(records)
        rows = [
            (
                session_id,
                record.sequence,
                record.recorded_at.isoformat(),
                serialize_record(record),
            )
            for record in records
        ]
        async with self._lock(session_id):
            with self._connection() as connection:
                self._commit_waits(connection, True)
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute(
                    "SELECT 1 FROM records WHERE session_id = ? LIMIT 1", (session_id,)
                ).fetchone():
                    connection.rollback()
                    raise session_exists_error()
                connection.executemany(
                    "INSERT INTO records(session_id, sequence, recorded_at, data) "
                    "VALUES (?, ?, ?, ?)",
                    rows,
                )
                connection.commit()

    def load(self, session_id: str) -> tuple[list[CheckpointRecord], list[str]]:
        """The session's records ordered by sequence; corrupt rows are skipped
        and reported, mirroring the filesystem backend (FR-083).
        """
        if not self._has_database():
            return [], []
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT data FROM records WHERE session_id = ? ORDER BY sequence",
                (session_id,),
            ).fetchall()
        records: list[CheckpointRecord] = []
        problems: list[str] = []
        for (data,) in rows:
            record = deserialize_record(data)
            if record is None:
                problems.append(
                    f"skipped a corrupt checkpoint record in session {session_id}"
                )
            else:
                records.append(record)
        return records, problems

    def list_sessions(self) -> list[SessionSummary]:
        """Identity and recency, newest first (FR-085); a missing database is an
        empty listing, not an error. ``last_active_at`` is the session's latest
        ``recorded_at``.
        """
        if not self._has_database():
            return []
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT session_id, recorded_at, data FROM records "
                "ORDER BY session_id, sequence"
            ).fetchall()
        summaries: list[SessionSummary] = []
        for session_id, group in groupby(rows, key=itemgetter(0)):
            meta: SessionMetaRecord | None = None
            last_active: datetime | None = None
            for _session_id, recorded_at, data in group:
                moment = datetime.fromisoformat(recorded_at)
                if last_active is None or moment > last_active:
                    last_active = moment
                record = deserialize_record(data)
                if isinstance(record, SessionMetaRecord):
                    meta = record  # the latest session-meta wins (030)
            if meta is None or last_active is None:
                continue
            summaries.append(
                SessionSummary(
                    session_id=session_id,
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
        """Insert a fresh session-meta carrying the new title (030); latest
        wins. A no-op on an unknown session."""
        await self.update_session_metadata(session_id, label=title)

    def delete_session(self, session_id: str) -> None:
        """Remove all rows for the session; idempotent if absent (030)."""
        if not self._has_database():
            return
        with self._connection() as connection:
            self._commit_waits(connection, True)
            connection.execute(
                "DELETE FROM records WHERE session_id = ?", (session_id,)
            )
            connection.commit()

    @staticmethod
    def _latest_meta(records: list[CheckpointRecord]) -> SessionMetaRecord | None:
        found: SessionMetaRecord | None = None
        for record in records:
            if isinstance(record, SessionMetaRecord):
                found = record
        return found
