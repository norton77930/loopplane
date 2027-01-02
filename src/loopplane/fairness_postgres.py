"""Postgres turn permits (086; ADR 0021 D2). Same schedule() as in-memory."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio

from loopplane.fairness_permits import (
    PermitBook,
    PermitWaiter,
    TurnPermit,
    TurnPermitUnavailable,
    _give_back,
    schedule,
)

_SCHEMA_META = (
    "CREATE TABLE IF NOT EXISTS turn_meta ("
    "id INTEGER PRIMARY KEY, "
    "last_started TEXT, "
    "consecutive INTEGER NOT NULL)"
)
_SCHEMA_PERMITS = (
    "CREATE TABLE IF NOT EXISTS turn_permits ("
    "permit_id TEXT PRIMARY KEY, "
    "principal_id TEXT NOT NULL, "
    "holder_id TEXT NOT NULL, "
    "expires_at TIMESTAMPTZ NOT NULL)"
)
_SCHEMA_WAITERS = (
    "CREATE TABLE IF NOT EXISTS turn_waiters ("
    "waiter_id TEXT PRIMARY KEY, "
    "principal_id TEXT NOT NULL, "
    "holder_id TEXT NOT NULL, "
    "active_cap INTEGER NOT NULL, "
    "consecutive_cap INTEGER NOT NULL, "
    "ttl_seconds DOUBLE PRECISION NOT NULL, "
    "enqueued_at TIMESTAMPTZ NOT NULL)"
)


# How long a permit waits for the turn it was granted to. A worker that was killed
# leaves its waits behind and never takes what they are granted.
_CLAIM_SECONDS = 5.0
# Marks a wait whose worker sets the whole time when it takes the permit. Versions up
# to 0.10.3 do not, so a wait of theirs is granted the whole time at once.
_CLAIMS = "claims-"
# All turns of all workers go through one lock. The database takes it from a worker that
# holds it and does nothing for the first time: one that froze or lost its network.
_IDLE_SECONDS = 5
# The database refuses a statement that waits longer for the lock. Many waiting turns
# can keep a healthy one waiting for several seconds.
_STATEMENT_SECONDS = 30
# The worker gives up a call by itself then, connecting included: over a dead connection
# it hears nothing. It must be less than the 40 seconds that a 60-second permit has left
# when it is renewed. Connecting has no shorter limit: under load it can take over 5.
_GIVE_UP_SECONDS = 35


class _WouldWait(Exception):
    """Internal: this waiter was not granted yet; async take retries."""


def _drop_expired(book: PermitBook, now: datetime) -> None:
    """Drop expired permits, and all waits of their workers, which are likely gone. A
    worker that lives asks again within moments and gets its place back."""

    gone = {p.holder_id for p in book.permits.values() if p.expires_at <= now}
    if gone:
        book.permits = {
            key: permit
            for key, permit in book.permits.items()
            if permit.expires_at > now
        }
        book.waiters = [w for w in book.waiters if w.holder_id not in gone]


def _schedule(book: PermitBook, now: datetime, asking: str | None = None) -> None:
    """``schedule``, but a permit for a wait other than ``asking`` is short at first."""

    _drop_expired(book, now)
    before = set(book.permits)
    schedule(book, now)
    claim_until = now + timedelta(seconds=_CLAIM_SECONDS)
    for key, permit in book.permits.items():
        if key not in before and key != asking and key.startswith(_CLAIMS):
            book.permits[key] = replace(
                permit, expires_at=min(permit.expires_at, claim_until)
            )


def _require_psycopg() -> Any:
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - simulated absence in tests
        raise RuntimeError(
            "PostgresTurnPermitStore requires psycopg; install loopplane[postgres]"
        ) from exc
    return psycopg


def _lock_book(connection: Any) -> None:
    """Keep every other writer out until the transaction ends. Set here, the two time
    limits need no ``options``, which would replace those of the caller's conninfo."""

    connection.execute(
        "SELECT set_config('idle_in_transaction_session_timeout', %s, true), "
        "set_config('statement_timeout', %s, true)",
        (f"{_IDLE_SECONDS}s", f"{_STATEMENT_SECONDS}s"),
    )
    connection.execute("SELECT id FROM turn_meta WHERE id = 1 FOR UPDATE")


async def _call[T](work: Callable[..., T], *args: Any) -> T:
    """Run ``work`` in a thread, which is left behind when it takes too long."""

    try:
        with anyio.fail_after(_GIVE_UP_SECONDS):
            return await anyio.to_thread.run_sync(work, *args, abandon_on_cancel=True)
    except TimeoutError as exc:
        raise TurnPermitUnavailable from exc


class PostgresTurnPermitStore:
    def __init__(self, conninfo: str) -> None:
        self._psycopg = _require_psycopg()
        self._conninfo = conninfo
        self._ensure_schema()

    def __repr__(self) -> str:
        return "PostgresTurnPermitStore(conninfo=<redacted>)"

    def __str__(self) -> str:
        return "PostgresTurnPermitStore(conninfo=<redacted>)"

    def _ensure_schema(self) -> None:
        connection = self._psycopg.connect(self._conninfo)
        try:
            connection.execute(_SCHEMA_META)
            connection.execute(_SCHEMA_PERMITS)
            connection.execute(_SCHEMA_WAITERS)
            connection.execute(
                "INSERT INTO turn_meta(id, last_started, consecutive) "
                "VALUES (1, NULL, 0) ON CONFLICT (id) DO NOTHING"
            )
            connection.commit()
        except Exception as exc:
            raise TurnPermitUnavailable from exc
        finally:
            connection.close()

    def _connect(self) -> Any:
        try:
            return self._psycopg.connect(self._conninfo)
        except Exception as exc:
            raise TurnPermitUnavailable from exc

    def _load_book(self, connection: Any) -> PermitBook:
        _lock_book(connection)
        meta = connection.execute(
            "SELECT last_started, consecutive FROM turn_meta WHERE id = 1"
        ).fetchone()
        permit_rows = connection.execute(
            "SELECT permit_id, principal_id, holder_id, expires_at FROM turn_permits"
        ).fetchall()
        waiter_rows = connection.execute(
            "SELECT waiter_id, principal_id, holder_id, active_cap, "
            "consecutive_cap, ttl_seconds, enqueued_at FROM turn_waiters "
            "ORDER BY enqueued_at, waiter_id"
        ).fetchall()
        last_started = meta[0] if meta is not None else None
        consecutive = int(meta[1]) if meta is not None else 0
        permits = {
            row[0]: TurnPermit(
                permit_id=row[0],
                principal_id=row[1],
                holder_id=row[2],
                expires_at=row[3],
            )
            for row in permit_rows
        }
        waiters = [
            PermitWaiter(
                waiter_id=row[0],
                principal_id=row[1],
                holder_id=row[2],
                active_cap=int(row[3]),
                consecutive_cap=int(row[4]),
                ttl=timedelta(seconds=float(row[5])),
                enqueued_at=row[6],
            )
            for row in waiter_rows
        ]
        return PermitBook(
            permits=permits,
            waiters=waiters,
            last_started=last_started,
            consecutive=consecutive,
        )

    def _save_book(self, connection: Any, book: PermitBook) -> None:
        connection.execute("DELETE FROM turn_waiters")
        connection.execute("DELETE FROM turn_permits")
        connection.execute(
            "UPDATE turn_meta SET last_started = %s, consecutive = %s WHERE id = 1",
            (book.last_started, book.consecutive),
        )
        for permit in book.permits.values():
            connection.execute(
                "INSERT INTO turn_permits("
                "permit_id, principal_id, holder_id, expires_at) "
                "VALUES (%s, %s, %s, %s)",
                (
                    permit.permit_id,
                    permit.principal_id,
                    permit.holder_id,
                    permit.expires_at,
                ),
            )
        now = datetime.now(UTC)
        for waiter in book.waiters:
            connection.execute(
                "INSERT INTO turn_waiters("
                "waiter_id, principal_id, holder_id, active_cap, "
                "consecutive_cap, ttl_seconds, enqueued_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    waiter.waiter_id,
                    waiter.principal_id,
                    waiter.holder_id,
                    waiter.active_cap,
                    waiter.consecutive_cap,
                    waiter.ttl.total_seconds(),
                    waiter.enqueued_at or now,
                ),
            )

    def _take_once_sync(
        self,
        waiter_id: str,
        principal_id: str,
        holder_id: str,
        active_cap: int,
        consecutive_cap: int,
        ttl: timedelta,
        asked_at: datetime,
        given_up: threading.Event,
    ) -> TurnPermit:
        connection = self._connect()
        try:
            with connection.transaction():
                book = self._load_book(connection)
                if given_up.is_set():  # asked under the lock that cancelling takes
                    raise _WouldWait
                now = datetime.now(UTC)  # not earlier: the lock can take long
                _drop_expired(book, now)
                # By the wait, not by the holder: a worker has one holder id for all
                # its turns, and two of them must not share a permit.
                claimed = book.permits.get(waiter_id)
                if claimed is not None:
                    claimed = replace(claimed, expires_at=now + ttl)
                    book.permits[waiter_id] = claimed
                    self._save_book(connection, book)
                    return claimed
                mine = next(
                    (
                        waiter
                        for waiter in book.waiters
                        if waiter.waiter_id == waiter_id
                    ),
                    None,
                )
                if mine is None:
                    mine = PermitWaiter(
                        waiter_id=waiter_id,
                        principal_id=principal_id,
                        holder_id=holder_id,
                        active_cap=active_cap,
                        consecutive_cap=consecutive_cap,
                        ttl=ttl,
                        enqueued_at=asked_at,
                    )
                    book.waiters.append(mine)
                    # The order of _load_book: this wait may have been dropped before.
                    book.waiters.sort(
                        key=lambda waiter: (waiter.enqueued_at, waiter.waiter_id)
                    )
                _schedule(book, now, asking=waiter_id)
                self._save_book(connection, book)
                if mine.permit is not None:
                    return mine.permit
        except TurnPermitUnavailable:
            raise
        except _WouldWait:
            raise
        except Exception as exc:
            raise TurnPermitUnavailable from exc
        finally:
            connection.close()
        raise _WouldWait

    def _cancel_waiter_sync(self, waiter_id: str) -> None:
        """Remove the waiter, or the permit it was granted and has not taken yet."""
        connection = self._connect()
        try:
            with connection.transaction():
                book = self._load_book(connection)
                book.waiters = [
                    waiter for waiter in book.waiters if waiter.waiter_id != waiter_id
                ]
                book.permits.pop(waiter_id, None)
                _schedule(book, datetime.now(UTC))
                self._save_book(connection, book)
        except TurnPermitUnavailable:
            raise
        except Exception as exc:
            raise TurnPermitUnavailable from exc
        finally:
            connection.close()

    async def take(
        self,
        principal_id: str,
        holder_id: str,
        *,
        active_cap: int,
        consecutive_cap: int,
        ttl: timedelta,
    ) -> TurnPermit:
        if active_cap < 1 or consecutive_cap < 1:
            raise ValueError("caps must be >= 1")
        waiter_id = _CLAIMS + uuid.uuid4().hex
        asked_at = datetime.now(UTC)
        # A call to a database that hangs is left behind when the wait ends. Should it
        # go on later, it sees this and takes nothing.
        given_up = threading.Event()
        try:
            while True:
                try:
                    return await _call(
                        self._take_once_sync,
                        waiter_id,
                        principal_id,
                        holder_id,
                        active_cap,
                        consecutive_cap,
                        ttl,
                        asked_at,
                        given_up,
                    )
                except _WouldWait:
                    await anyio.sleep(0.02)
        except BaseException:
            given_up.set()
            await _give_back(
                lambda: anyio.to_thread.run_sync(
                    self._cancel_waiter_sync, waiter_id, abandon_on_cancel=True
                )
            )
            raise

    def _heartbeat_sync(self, permit_id: str, holder_id: str, ttl: timedelta) -> bool:
        connection = self._connect()
        try:
            with connection.transaction():
                # _save_book writes all permits anew. Without the lock, a renewal
                # meanwhile misses its row, or the old time is written over it.
                _lock_book(connection)
                now = datetime.now(UTC)
                row = connection.execute(
                    "UPDATE turn_permits SET expires_at = %s "
                    "WHERE permit_id = %s AND holder_id = %s AND expires_at > %s "
                    "RETURNING permit_id",
                    (now + ttl, permit_id, holder_id, now),
                ).fetchone()
        except TurnPermitUnavailable:
            raise
        except Exception as exc:
            raise TurnPermitUnavailable from exc
        finally:
            connection.close()
        return row is not None

    async def heartbeat(
        self, permit_id: str, holder_id: str, *, ttl: timedelta
    ) -> bool:
        return await _call(self._heartbeat_sync, permit_id, holder_id, ttl)

    def _release_sync(self, permit_id: str, holder_id: str) -> None:
        connection = self._connect()
        try:
            with connection.transaction():
                book = self._load_book(connection)
                permit = book.permits.get(permit_id)
                if permit is None or permit.holder_id != holder_id:
                    return
                book.permits.pop(permit_id, None)
                _schedule(book, datetime.now(UTC))
                self._save_book(connection, book)
        except TurnPermitUnavailable:
            raise
        except Exception as exc:
            raise TurnPermitUnavailable from exc
        finally:
            connection.close()

    async def release(self, permit_id: str, holder_id: str) -> None:
        await _call(self._release_sync, permit_id, holder_id)
