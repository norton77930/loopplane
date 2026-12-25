"""An offline, in-memory psycopg stub for the PostgresCheckpointStore tests (060).

Faithfully models the small set of SQL the backend issues (CREATE TABLE / INSERT /
the SELECTs / DELETE) over an in-memory row store keyed by ``conninfo``, so the
checkpoint contract suite runs against Postgres with NO running database. Use a
unique ``conninfo`` per test (e.g. from ``tmp_path``) so stores do not bleed.

Changes are seen by their own connection at once and by others after ``commit``;
``rollback`` and ``close`` drop what was not committed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

import pytest

# conninfo -> list of (session_id, sequence, recorded_at, data) rows
_STORES: dict[str, list[tuple[Any, ...]]] = {}


_Rows = list[tuple[Any, ...]]


class _FakeCursor:
    def __init__(self, connection: _FakeConnection, rows: _Rows) -> None:
        self._connection = connection
        self._rows = rows

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def executemany(self, sql: str, rows: Iterable[tuple[Any, ...]]) -> None:
        for row in rows:
            self._connection.execute(sql, row)

    def fetchall(self) -> _Rows:
        return self._rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _FakeConnection:
    def __init__(self, store: _Rows) -> None:
        self._store = store
        self._changes: list[Callable[[_Rows], None]] = []

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self, [])

    def _seen(self) -> _Rows:
        rows = list(self._store)
        for change in self._changes:
            change(rows)
        return rows

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> _FakeCursor:
        args = params or ()
        if sql.startswith("CREATE TABLE"):
            return _FakeCursor(self, [])
        if sql.startswith("INSERT INTO records"):
            row = tuple(args)
            if any(seen[:2] == row[:2] for seen in self._seen()):
                import psycopg

                raise psycopg.errors.UniqueViolation("duplicate key")
            self._changes.append(lambda rows: rows.append(row))
            return _FakeCursor(self, [])
        if sql.startswith("SELECT 1 FROM records WHERE session_id"):
            matched = [(1,) for r in self._seen() if r[0] == args[0]]
            return _FakeCursor(self, matched[:1])
        if sql.startswith("SELECT data FROM records WHERE session_id"):
            sid = args[0]
            matched = sorted(
                (r for r in self._seen() if r[0] == sid), key=lambda r: r[1]
            )
            return _FakeCursor(self, [(r[3],) for r in matched])
        if sql.startswith("SELECT session_id, recorded_at, data"):
            matched = sorted(self._seen(), key=lambda r: (r[0], r[1]))
            return _FakeCursor(self, [(r[0], r[2], r[3]) for r in matched])
        if sql.startswith("DELETE FROM records WHERE session_id"):
            sid = args[0]

            def delete(rows: _Rows) -> None:
                rows[:] = [r for r in rows if r[0] != sid]

            self._changes.append(delete)
            return _FakeCursor(self, [])
        raise AssertionError(f"unexpected SQL in the psycopg stub: {sql!r}")

    def commit(self) -> None:
        for change in self._changes:
            change(self._store)
        self._changes.clear()

    def rollback(self) -> None:
        self._changes.clear()

    def close(self) -> None:
        self._changes.clear()


def patch_psycopg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch ``psycopg.connect`` to the in-memory stub (offline; no real DB)."""
    import psycopg

    def fake_connect(conninfo: str, *args: Any, **kwargs: Any) -> _FakeConnection:
        return _FakeConnection(_STORES.setdefault(conninfo, []))

    monkeypatch.setattr(psycopg, "connect", fake_connect)


def corrupt(conninfo: str, session_id: str, sequence: int = 9999) -> None:
    """Inject a corrupt data row directly into the in-memory store."""
    _STORES.setdefault(conninfo, []).append(
        (
            session_id,
            sequence,
            datetime(2026, 6, 13, 12, tzinfo=UTC).isoformat(),
            "{this is not valid json",
        )
    )


def fail_second_insert(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second INSERT from now on fails, once."""
    execute = _FakeConnection.execute
    inserts = 0

    def failing(
        self: _FakeConnection, sql: str, params: tuple[Any, ...] | None = None
    ) -> _FakeCursor:
        nonlocal inserts
        inserts += sql.startswith("INSERT")
        if inserts == 2 and sql.startswith("INSERT"):
            raise RuntimeError("injected failure")
        return execute(self, sql, params)

    monkeypatch.setattr(_FakeConnection, "execute", failing)
