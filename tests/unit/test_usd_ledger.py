"""Unit 062: the durable USD ledger (UsdLedger) + its three backends.

A shared parametrized contract over File / SQLite / Postgres-via-stub (offline; no
running DB) asserting the UsdLedger Protocol: add returns the new post-increment total,
get reads it back, an unseen key is Decimal(0), keys are independent, money is exact
Decimal (no float drift), and — the load-bearing case — concurrent same-key adds never
lose an increment. Plus the Postgres import-guard + DSN-not-echoed.
"""

from __future__ import annotations

import builtins
import sqlite3
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import pytest

from loopplane.ledger import (
    FileUsdLedger,
    PostgresUsdLedger,
    SqliteUsdLedger,
    UsdLedger,
)
from loopplane.ledger import file as file_module
from tests import usd_ledger_stub

pytestmark = pytest.mark.anyio


@pytest.fixture(params=["file", "sqlite", "postgres"])
def ledger(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> UsdLedger:
    if request.param == "file":
        return FileUsdLedger(tmp_path)
    if request.param == "postgres":
        pytest.importorskip("psycopg")
        usd_ledger_stub.patch_psycopg(monkeypatch)
        return PostgresUsdLedger(f"postgresql://stub/{tmp_path.name}")
    return SqliteUsdLedger(tmp_path / "ledger.sqlite3")


# --- the shared UsdLedger contract (all three backends) ----------------------


async def test_add_returns_new_total_and_get_reflects_it(ledger: UsdLedger) -> None:
    assert await ledger.add("alice", "2026-06", Decimal("0.10")) == Decimal("0.10")
    assert await ledger.add("alice", "2026-06", Decimal("0.05")) == Decimal("0.15")
    assert ledger.get("alice", "2026-06") == Decimal("0.15")


async def test_get_unseen_is_zero(ledger: UsdLedger) -> None:
    assert ledger.get("nobody", "2026-06") == Decimal(0)


async def test_keys_are_independent(ledger: UsdLedger) -> None:
    await ledger.add("alice", "2026-06", Decimal("1"))
    await ledger.add("alice", "2026-07", Decimal("2"))  # same principal, next month
    await ledger.add("bob", "2026-06", Decimal("3"))  # different principal
    assert ledger.get("alice", "2026-06") == Decimal("1")
    assert ledger.get("alice", "2026-07") == Decimal("2")
    assert ledger.get("bob", "2026-06") == Decimal("3")


async def test_exact_decimal_no_float_drift(ledger: UsdLedger) -> None:
    for _ in range(10):
        await ledger.add("alice", "2026-06", Decimal("0.1"))
    # 0.1 * 10 is exactly 1.0 in Decimal (would drift under float).
    assert ledger.get("alice", "2026-06") == Decimal("1.0")
    big = await ledger.add("alice", "2026-06", Decimal("1234567.89"))
    assert big == Decimal("1234568.89")


async def test_concurrent_adds_never_lose_an_increment(ledger: UsdLedger) -> None:
    # The load-bearing property: 50 concurrent adds to ONE (principal, month) must sum
    # exactly (no lost update). File/SQLite serialize via the per-key lock; the Postgres
    # stub models the DB's atomic upsert.
    async with anyio.create_task_group() as task_group:
        for _ in range(50):
            task_group.start_soon(ledger.add, "alice", "2026-06", Decimal("0.01"))
    assert ledger.get("alice", "2026-06") == Decimal("0.50")


# --- a write that is given up (the budget checker waits only so long) ---------


class _HeldWrite:
    """Holds the first write back just before it lands."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached, self.release = threading.Event(), threading.Event()
        self.landed = threading.Event()
        hold = self._hold

        class Connection(sqlite3.Connection):
            def commit(self) -> None:
                hold(super().commit)

        real_connect, real_replace = sqlite3.connect, file_module._replace
        monkeypatch.setattr(
            sqlite3, "connect", lambda path: real_connect(path, factory=Connection)
        )
        monkeypatch.setattr(
            file_module, "_replace", lambda *paths: hold(lambda: real_replace(*paths))
        )
        real_execute = usd_ledger_stub._FakeConnection.execute

        def execute(connection: Any, sql: str, params: Any = None) -> Any:
            if sql.startswith("INSERT"):
                return hold(lambda: real_execute(connection, sql, params))
            return real_execute(connection, sql, params)

        monkeypatch.setattr(usd_ledger_stub._FakeConnection, "execute", execute)

    def _hold(self, land: Callable[[], Any]) -> Any:
        first = not self.reached.is_set()
        self.reached.set()
        if first:
            assert self.release.wait(10), "the write held the event loop up"
        result = land()
        if first:
            self.landed.set()
        return result


async def test_a_write_that_is_given_up_lands_once_and_spoils_no_other(
    ledger: UsdLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ledger.add("alice", "2026-06", Decimal("1"))
    held = _HeldWrite(monkeypatch)
    answers: list[Decimal] = []

    async def add(usd: str) -> None:
        answers.append(await ledger.add("alice", "2026-06", Decimal(usd)))

    try:
        with anyio.fail_after(30):
            async with anyio.create_task_group() as given_up:
                given_up.start_soon(add, "2")
                await anyio.to_thread.run_sync(held.reached.wait, 10)
                given_up.cancel_scope.cancel()
            assert answers == []
            async with anyio.create_task_group() as group:
                group.start_soon(add, "4")
                await anyio.wait_all_tasks_blocked()
                held.release.set()
            await anyio.to_thread.run_sync(held.landed.wait, 10)
    finally:
        held.release.set()

    assert ledger.get("alice", "2026-06") == Decimal("7")


@pytest.mark.parametrize("backend", ["file", "sqlite"])
async def test_two_ledgers_of_one_process_on_the_same_place_lose_nothing(
    backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def build() -> UsdLedger:
        if backend == "file":
            return FileUsdLedger(tmp_path)
        return SqliteUsdLedger(tmp_path / "ledger.sqlite3")

    await build().add("alice", "2026-06", Decimal("1"))
    held = _HeldWrite(monkeypatch)
    try:
        with anyio.fail_after(30):
            async with anyio.create_task_group() as group:
                group.start_soon(build().add, "alice", "2026-06", Decimal("2"))
                await anyio.to_thread.run_sync(held.reached.wait, 10)
                group.start_soon(build().add, "alice", "2026-06", Decimal("4"))
                await anyio.wait_all_tasks_blocked()
                held.release.set()
    finally:
        held.release.set()

    assert build().get("alice", "2026-06") == Decimal("7")


async def test_a_read_rides_out_a_write_that_replaces_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows denies the read for a moment; ``add`` works in another thread.
    ledger = FileUsdLedger(tmp_path)
    await ledger.add("alice", "2026-06", Decimal("1"))
    real_read, denied = Path.read_text, [PermissionError(13, "denied")]

    def read_text(path: Path, *args: Any, **kwargs: Any) -> str:
        if denied:
            raise denied.pop()
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert ledger.get("alice", "2026-06") == Decimal("1")


# --- Postgres-specific: import-guard + DSN public-safety ---------------------


def test_postgres_import_guard_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "psycopg":
            raise ImportError("simulated: psycopg not installed")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match=r"loopplane\[postgres\]"):
        PostgresUsdLedger("postgresql://x/db")


def test_dsn_is_never_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("psycopg")
    usd_ledger_stub.patch_psycopg(monkeypatch)
    dsn = "postgresql://user:do-not-echo-pw@host/db"
    ledger = PostgresUsdLedger(dsn)
    assert "do-not-echo-pw" not in repr(ledger)
    assert "do-not-echo-pw" not in str(ledger)


def test_sqlite_closes_the_database_that_it_cannot_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "ledger.db"
    database.write_bytes(b"not a database" * 100)
    real_connect = sqlite3.connect
    opened: list[sqlite3.Connection] = []

    def connect(path: Path) -> sqlite3.Connection:
        opened.append(real_connect(path))
        return opened[-1]

    monkeypatch.setattr(sqlite3, "connect", connect)

    with pytest.raises(sqlite3.DatabaseError):
        SqliteUsdLedger(database).get("owner", "2027-01")

    with pytest.raises(sqlite3.ProgrammingError):  # a closed connection
        opened[0].execute("SELECT 1")
