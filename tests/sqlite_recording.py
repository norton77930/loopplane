"""Records what the SQLite checkpoint store does with its connections.

``record_sqlite`` makes every new ``sqlite3`` connection a recording one. A test then
sees the statements, the commits that waited for the disk, and how much of the
write-ahead log such a commit made durable. It can also make one step fail.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

WAITS = 2  # PRAGMA synchronous=FULL
DOES_NOT_WAIT = 1  # PRAGMA synchronous=NORMAL


@dataclass
class SqliteRecording:
    """``statements`` of all connections in order; ``commits`` holds the
    ``synchronous`` level of each commit."""

    opened: int = 0
    statements: list[str] = field(default_factory=list)
    commits: list[int] = field(default_factory=list)
    # The durable length of the log, by the database file it belongs to.
    durable_log: dict[Path, int] = field(default_factory=dict)
    # Statements that raise instead of running; "COMMIT" fails one commit.
    failing: set[str] = field(default_factory=set)
    # Statements that another one replaces.
    answers: dict[str, str] = field(default_factory=dict)

    def fail_if_asked(self, statement: str, *, once: bool = False) -> None:
        if statement in self.failing:
            if once:
                self.failing.discard(statement)
            raise sqlite3.OperationalError(f"injected failure: {statement}")


def record_sqlite(monkeypatch: pytest.MonkeyPatch) -> SqliteRecording:
    recording = SqliteRecording()
    connect = sqlite3.connect

    class _Connection(sqlite3.Connection):
        def execute(self, sql: str, *parameters: Any) -> sqlite3.Cursor:
            recording.statements.append(sql)
            recording.fail_if_asked(sql)
            return super().execute(recording.answers.get(sql, sql), *parameters)

        def commit(self) -> None:
            recording.statements.append("COMMIT")
            recording.fail_if_asked("COMMIT", once=True)
            level = super().execute("PRAGMA synchronous").fetchone()[0]
            super().commit()
            recording.commits.append(level)
            if level == WAITS:
                name = super().execute("PRAGMA database_list").fetchone()[2]
                recording.durable_log[Path(name).resolve()] = _size(log_of(Path(name)))

        def rollback(self) -> None:
            recording.statements.append("ROLLBACK")
            super().rollback()

    def recording_connect(*args: Any, **options: Any) -> sqlite3.Connection:
        recording.opened += 1
        return connect(*args, **{**options, "factory": _Connection})

    monkeypatch.setattr(sqlite3, "connect", recording_connect)
    return recording


def stop_at_second_insert(
    stop: Callable[[], object],
) -> Callable[..., sqlite3.Connection]:
    """A ``sqlite3.connect`` that calls ``stop`` once, between two inserted rows."""

    connect = sqlite3.connect
    inserts = 0

    def count(sql: str) -> None:
        nonlocal inserts
        inserts += sql.startswith("INSERT")
        if inserts == 2:
            inserts += 1
            stop()

    class _Connection(sqlite3.Connection):
        def execute(self, sql: str, *parameters: Any) -> sqlite3.Cursor:
            count(sql)
            return super().execute(sql, *parameters)

        def executemany(self, sql: str, rows: Any) -> sqlite3.Cursor:
            def counted() -> Iterator[Any]:
                for row in rows:
                    count(sql)
                    yield row

            return super().executemany(sql, counted())

    def stopping_connect(*args: Any, **options: Any) -> sqlite3.Connection:
        return connect(*args, **{**options, "factory": _Connection})

    return stopping_connect


def log_of(database: Path) -> Path:
    return database.with_name(f"{database.name}-wal")


def journal_mode_bytes(database: Path) -> bytes:
    """``b"\\x02\\x02"`` for a file marked as WAL, ``b"\\x01\\x01"`` otherwise."""

    with database.open("rb") as handle:
        return handle.read(20)[18:20]


def leave_a_journal(database: Path, copy: Callable[[], object]) -> None:
    """Call ``copy`` while SQLite is in the middle of a commit in the old mode.

    A full page cache makes it write the journal and then pages of the database
    early, which is the state between the two steps of a large commit.
    """

    connection = sqlite3.connect(database, isolation_level=None)
    try:
        connection.execute("PRAGMA cache_size=2")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("CREATE TABLE unfinished (x)")  # changes the first page
        for sequence in range(300):
            connection.execute(
                "INSERT INTO records VALUES ('unfinished', ?, 't', ?)",
                (sequence, "y" * 900),
            )
        copy()
        connection.execute("ROLLBACK")
    finally:
        connection.close()


def copy_after_power_failure(
    source: Path, destination: Path, recording: SqliteRecording
) -> None:
    """Copy a profile in use as a power failure would leave it.

    Every other file reached the disk. Of a log only the part is left that a commit
    waited for.
    """

    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns("*-shm", "profile-owner.lock"),
    )
    for log in destination.rglob("*-wal"):
        live = source / log.relative_to(destination)
        database = live.with_name(live.name.removesuffix("-wal"))
        os.truncate(log, recording.durable_log.get(database.resolve(), 0))


def _size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0
