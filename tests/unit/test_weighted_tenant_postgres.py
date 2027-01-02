from __future__ import annotations

import builtins
import threading
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import anyio
import pytest

from loopplane import fairness_permits, fairness_weighted
from loopplane.fairness import (
    PlatformFairnessPolicy,
    TurnPermit,
    TurnPermitUnavailable,
)
from loopplane.fairness_permits import TurnPermitRenewalLost, hold_turn
from loopplane.fairness_weighted import (
    WeightedInMemoryTurnPermitStore,
    WeightedPlatformFairness,
    WeightedTurnPolicy,
    _Request,
    _schedule,
)
from loopplane.fairness_weighted_postgres import WeightedPostgresTurnPermitStore
from tests.weighted_pg_stub import Database

TTL = timedelta(seconds=60)


@pytest.fixture
def database(monkeypatch):
    db = Database()
    monkeypatch.setattr(
        "loopplane.fairness_weighted_postgres._require_psycopg", lambda: db
    )
    return db


def config():
    return WeightedTurnPolicy({"a": 3, "b": 1}, active_cap=1, consecutive_cap=3)


@pytest.mark.anyio
async def test_separate_instances_persist_complete_cycle_shares(database):
    left = WeightedPostgresTurnPermitStore("stub", policy=config())
    right = WeightedPostgresTurnPermitStore("stub", policy=config())

    def seed(book, now):
        for tenant in ["a", "b"]:
            book.waiters.extend(
                _Request(f"{tenant}-{i}", tenant, now + TTL, TTL) for i in range(400)
            )

    await left._mutate(seed)
    starts = []
    for index in range(400):

        def grant(book, now):
            _schedule(book, config(), now)
            permit = next(iter(book.permits.values()))
            del book.permits[permit.permit_id]
            return permit.principal_id

        starts.append(await (left if index % 2 else right)._mutate(grant))
    assert Counter(starts) == {"a": 300, "b": 100}
    assert all(options["connect_timeout"] > 0 for options in database.options)


def test_configuration_mismatch_does_not_replace_existing_state(database):
    WeightedPostgresTurnPermitStore("stub", policy=config())
    original = database.row
    with pytest.raises(ValueError, match="policy"):
        WeightedPostgresTurnPermitStore(
            "stub", policy=WeightedTurnPolicy({"a": 2}, active_cap=1, consecutive_cap=3)
        )
    assert database.row == original


@pytest.mark.anyio
async def test_acquisition_heartbeat_release_and_rollback(database):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    permit = await store.take("a", "one", active_cap=1, consecutive_cap=3, ttl=TTL)
    assert await store.heartbeat(permit.permit_id, "one", ttl=TTL)
    assert not await store.heartbeat(permit.permit_id, "wrong", ttl=TTL)
    before = database.row
    database.fail_update = True
    with pytest.raises(TurnPermitUnavailable):
        await store.release(permit.permit_id, "one")
    assert database.row == before
    database.fail_update = False
    await store.release(permit.permit_id, "one")
    assert not await store.heartbeat(permit.permit_id, "one", ttl=TTL)


@pytest.mark.anyio
async def test_each_lock_has_time_limits_that_leave_the_callers_options(database):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    permit = await store.take("a", "one", active_cap=1, consecutive_cap=3, ttl=TTL)
    assert await store.heartbeat(permit.permit_id, "one", ttl=TTL)
    await store.release(permit.permit_id, "one")
    assert database.unlimited_locks == 0
    # 5 seconds are not enough to connect when many turns wait.
    assert database.options == [{"connect_timeout": 35}] * 4


@pytest.mark.anyio
@pytest.mark.parametrize("running", [True, False])
async def test_a_connection_that_went_dead_is_given_up(database, monkeypatch, running):
    """A running turn must end before its permit does, and a turn that asks must not
    wait without end."""

    from tests.weighted_pg_stub import Connection

    dead = threading.Event()
    over = threading.Event()
    execute = Connection.execute

    def answer(self, sql, params=()):
        if dead.is_set():
            over.wait(10)
        return execute(self, sql, params)

    monkeypatch.setattr(Connection, "execute", answer)
    monkeypatch.setattr("loopplane.fairness_permits._GIVE_UP_SECONDS", 0.2)
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    ttl = timedelta(seconds=1.5)
    turn = hold_turn(store, "a", "one", active_cap=1, consecutive_cap=3, ttl=ttl)
    try:
        with anyio.fail_after(5):
            if running:
                with pytest.raises(TurnPermitRenewalLost):
                    async with turn as permit:
                        dead.set()
                        try:
                            await anyio.sleep(3)
                        finally:
                            ended = datetime.now(UTC)
                assert ended < permit.expires_at
            else:
                dead.set()
                with pytest.raises(TurnPermitUnavailable):
                    async with turn:
                        pass
                dead.clear()
                over.set()  # the abandoned call goes on now, and must take nothing
                await anyio.sleep(0.2)
                book = await store._mutate(lambda book, now: book)
                assert (book.permits, book.waiters) == ({}, [])
    finally:
        over.set()


@pytest.mark.anyio
async def test_a_permit_has_its_whole_time_when_the_turn_takes_it(database):
    """Another worker grants it; the turn may wait for the lock until it sees it."""

    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    granted = []

    def grant(book, now):
        permit = TurnPermit("early", "a", "one", now + timedelta(seconds=30))
        book.permits["early"] = permit
        granted.append(permit)

    await store._mutate(grant)
    permit = await store.take("a", "one", active_cap=1, consecutive_cap=3, ttl=TTL)
    assert permit.permit_id == "early"
    assert permit.expires_at - granted[0].expires_at >= timedelta(seconds=30)
    stored = await store._mutate(lambda book, now: book.permits["early"])
    assert stored == permit


@pytest.mark.anyio
async def test_the_waits_of_a_killed_worker_block_a_place_only_for_a_short_time():
    """A place granted to such a wait is free after 15 seconds, and the wait itself is
    gone after 40. A turn that takes its permit still gets the whole time."""

    clock = [datetime(2027, 1, 1, tzinfo=UTC)]
    store = WeightedInMemoryTurnPermitStore(config(), clock=lambda: clock[0])
    ask = partial(store.take, active_cap=1, consecutive_cap=3, ttl=TTL)
    running = await ask("run", "running")

    async with anyio.create_task_group() as killed:
        for name in ("dead-1", "dead-2", "dead-3"):
            killed.start_soon(ask, "a", name)
        # Not wait_all_tasks_blocked: it looks every 100 ms and the waits wake every
        # 20 ms, so on Linux it can find them awake each time, for ever.
        while len(store._book.waiters) < 3:
            await anyio.sleep(0.01)
        waiters = list(store._book.waiters)
        killed.cancel_scope.cancel()
    assert len(waiters) == 3
    store._book.waiters = waiters  # a killed worker takes nothing back
    start = clock[0]
    clock[0] += timedelta(seconds=39)  # the worst moment: the waits still count
    await store.release(running.permit_id, "running")

    started = []
    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:

            async def live():
                started.append(await ask("b", "live"))

            group.start_soon(live)
            while not started:
                await anyio.sleep(0.03)
                if not started:
                    clock[0] += timedelta(seconds=1)
    assert clock[0] - start <= timedelta(seconds=57)
    assert started[0].expires_at >= clock[0] + TTL - timedelta(seconds=1)


@pytest.mark.anyio
@pytest.mark.parametrize(("late", "same"), [(10, True), (16, False)])
async def test_a_granted_place_waits_15_seconds_for_its_turn(database, late, same):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    permits = []

    async def ask(name):
        permits.append(
            await store.take("a", name, active_cap=1, consecutive_cap=3, ttl=TTL)
        )

    await ask("running")
    async with anyio.create_task_group() as killed:
        killed.start_soon(ask, "waits")
        while not await store._mutate(lambda book, now: list(book.waiters)):
            await anyio.sleep(0.01)
        row = database.row
        killed.cancel_scope.cancel()
    database.row = row  # as if the cancelled turn had only been slow
    await store.release(permits[0].permit_id, "running")

    def later(book, now):
        (granted,) = book.permits.values()
        moved = replace(
            granted, expires_at=granted.expires_at - timedelta(seconds=late)
        )
        book.permits[granted.permit_id] = moved
        return granted.permit_id

    granted = await store._mutate(later)
    with anyio.fail_after(5):
        await ask("waits")
    assert (permits[1].permit_id == granted) is same
    assert permits[1].expires_at > datetime.now(UTC) + TTL - timedelta(seconds=5)


def test_a_wait_outlives_the_slowest_call():
    limit = timedelta(seconds=fairness_permits._GIVE_UP_SECONDS)
    assert fairness_weighted._SILENT > limit


def test_a_failed_renewal_ends_the_turn_before_its_permit():
    left = fairness_weighted._TTL.total_seconds() * 2 / 3  # when it is renewed
    assert fairness_permits._GIVE_UP_SECONDS < left


@pytest.mark.anyio
async def test_expired_permit_is_not_claimed_again(database):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    permit = await store.take("a", "one", active_cap=1, consecutive_cap=3, ttl=TTL)

    def expire(book, now):
        book.permits[permit.permit_id] = replace(
            permit, expires_at=datetime(2000, 1, 1, tzinfo=UTC)
        )

    await store._mutate(expire)
    replacement = await store.take("a", "one", active_cap=1, consecutive_cap=3, ttl=TTL)
    assert replacement.permit_id != permit.permit_id


def test_safe_construction_error_and_repr(database):
    store = WeightedPostgresTurnPermitStore("private-connection-value", policy=config())
    assert "private-connection-value" not in repr(store)
    database.unavailable = True
    with pytest.raises(TurnPermitUnavailable) as caught:
        WeightedPostgresTurnPermitStore("private-connection-value", policy=config())
    assert "private-connection-value" not in str(caught.value)


def test_driver_value_error_is_redacted(database, monkeypatch):
    from tests.weighted_pg_stub import Connection

    def fail(*args, **kwargs):
        raise ValueError("private-connection-value")

    monkeypatch.setattr(Connection, "execute", fail)
    with pytest.raises(TurnPermitUnavailable) as caught:
        WeightedPostgresTurnPermitStore("stub", policy=config())
    assert "private-connection-value" not in str(caught.value)


@pytest.mark.anyio
async def test_public_turns_across_two_durable_workers(database):
    left = WeightedPostgresTurnPermitStore("stub", policy=config())
    right = WeightedPostgresTurnPermitStore("stub", policy=config())
    workers = [
        WeightedPlatformFairness(PlatformFairnessPolicy(100, 1, 3), turn_permits=s)
        for s in (left, right)
    ]
    blocker = await left.take(
        "blocker", "blocker", active_cap=1, consecutive_cap=3, ttl=TTL
    )
    starts = []

    async def turn(tenant, index):
        async with workers[index % 2].model_turn(tenant):
            starts.append(tenant)

    with anyio.fail_after(15):
        async with anyio.create_task_group() as group:
            for index, tenant in enumerate(["a"] * 30 + ["b"] * 10):
                group.start_soon(turn, tenant, index)
            while await left._mutate(lambda book, now: len(book.waiters)) < 40:
                await anyio.sleep(0.01)
            await left.release(blocker.permit_id, "blocker")
    for prefix in range(4, 41, 4):
        assert Counter(starts[:prefix]) == {"a": prefix * 3 // 4, "b": prefix // 4}


@pytest.mark.anyio
async def test_identity_conflict_does_not_run_the_body(database, monkeypatch):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    await store.take("a", "fixed", active_cap=1, consecutive_cap=3, ttl=TTL)
    fairness = WeightedPlatformFairness(
        PlatformFairnessPolicy(100, 1, 3), turn_permits=store
    )

    class _Fixed:
        hex = "fixed"

    monkeypatch.setattr("loopplane.fairness_weighted.uuid.uuid4", lambda: _Fixed())
    calls = 0
    with pytest.raises(ValueError, match="identity"):
        async with fairness.model_turn("b"):
            calls += 1
    assert calls == 0


@pytest.mark.anyio
async def test_driver_outage_runs_an_admitted_turn_locally(database):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    fairness = WeightedPlatformFairness(
        PlatformFairnessPolicy(100, 1, 3), turn_permits=store
    )
    database.unavailable = True
    calls = 0
    async with fairness.model_turn("a"):
        calls += 1
    assert calls == 1


@pytest.mark.anyio
async def test_cap_mismatch_is_not_a_store_outage(database):
    store = WeightedPostgresTurnPermitStore("stub", policy=config())
    with pytest.raises(ValueError, match="policy"):
        await store.take("a", "one", active_cap=9, consecutive_cap=3, ttl=TTL)


def test_missing_extra_has_existing_install_hint(monkeypatch):
    original = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "psycopg":
            raise ImportError("not installed")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    with pytest.raises(RuntimeError, match=r"loopplane\[postgres\]"):
        WeightedPostgresTurnPermitStore("stub", policy=config())


@pytest.mark.anyio
async def test_the_next_turn_starts_before_the_last_release_has_returned():
    """A turn that gets the permit but not the worker's own slot loses its place."""

    second_runs = anyio.Event()
    in_time = []

    class SlowToReturn(WeightedInMemoryTurnPermitStore):
        async def release(self, permit_id, holder_id):
            await super().release(permit_id, holder_id)
            if not in_time:
                in_time.append(False)
                with anyio.move_on_after(1):
                    await second_runs.wait()
                    in_time[0] = True

    fairness = WeightedPlatformFairness(
        PlatformFairnessPolicy(100, 1, 3), turn_permits=SlowToReturn(config())
    )

    async def second():
        async with fairness.model_turn("b"):
            second_runs.set()

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            async with fairness.model_turn("a"):
                group.start_soon(second)
                await anyio.sleep(0.05)
    assert in_time == [True]
