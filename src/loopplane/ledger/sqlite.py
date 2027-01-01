"""SQLite USD-ledger storage (G22 Phase C, ADR 0010): the running USD total per
``(principal_id, month)`` in a local SQLite database, the :class:`~decimal.Decimal`
stored as TEXT (exact; never REAL/float, which would corrupt money). ``add``
reads-sums-upserts under a lock + a transaction and returns the new total.
Standard-library
``sqlite3`` only — no new dependency, offline.

**Single-process-honest**: the in-process lock gives NO cross-process atomicity — use
:class:`~loopplane.ledger.postgres.PostgresUsdLedger` for the multi-process story.
Implements the ``UsdLedger`` Protocol (``base.py``).
"""

from __future__ import annotations

import sqlite3
import threading
from decimal import Decimal
from pathlib import Path

from anyio import to_thread

from loopplane.long_paths import openable_path, plain_error_paths

# The longest name SQLite puts beside a database is the database's name and this.
_SIDE_SUFFIX = "-journal"
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS ledger ("
    "principal_id TEXT NOT NULL, "
    "month TEXT NOT NULL, "
    "usd_total TEXT NOT NULL, "
    "PRIMARY KEY (principal_id, month))"
)


class SqliteUsdLedger:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        # The database has one writer at a time in any case. The thread that writes
        # holds the lock, not the task: a cancelled task leaves a write under way.
        self._lock = threading.Lock()

    def _database(self) -> Path:
        return openable_path(self._db_path, room=len(_SIDE_SUFFIX))

    @plain_error_paths()
    def _connect(self) -> sqlite3.Connection:
        path = self._database()
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
        try:
            connection.execute(_SCHEMA)
        except Exception:
            connection.close()
            raise
        return connection

    async def add(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        """Read-sum-upsert ``(principal_id, month)`` in one transaction; return the new
        total (exact Decimal stored as TEXT). The work is done in a worker thread, which
        goes on to its end when the caller is cancelled."""
        return await to_thread.run_sync(
            self._add_sync, principal_id, month, usd, abandon_on_cancel=True
        )

    def _add_sync(self, principal_id: str, month: str, usd: Decimal) -> Decimal:
        with self._lock:
            connection = self._connect()
            try:
                # The write lock is taken before the total is read, so that another
                # ledger on the same database cannot add to it in between.
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT usd_total FROM ledger WHERE principal_id = ? AND month = ?",
                    (principal_id, month),
                ).fetchone()
                new_total = (Decimal(row[0]) if row is not None else Decimal(0)) + usd
                connection.execute(
                    "INSERT INTO ledger(principal_id, month, usd_total) "
                    "VALUES (?, ?, ?) "
                    "ON CONFLICT(principal_id, month) DO UPDATE "
                    "SET usd_total = excluded.usd_total",
                    (principal_id, month, str(new_total)),
                )
                connection.commit()
                return new_total
            finally:
                connection.close()

    @plain_error_paths()
    def get(self, principal_id: str, month: str) -> Decimal:
        if not self._database().is_file():
            return Decimal(0)
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT usd_total FROM ledger WHERE principal_id = ? AND month = ?",
                (principal_id, month),
            ).fetchone()
        finally:
            connection.close()
        return Decimal(row[0]) if row is not None else Decimal(0)
