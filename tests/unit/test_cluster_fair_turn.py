"""Unit 086: cluster-wide fair model-turn permits (ADR 0021)."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import pytest

from loopplane.fairness import (
    InMemoryTurnPermitStore,
    PlatformFairness,
    PlatformFairnessPolicy,
    TurnPermit,
    TurnPermitStore,
    TurnPermitUnavailable,
)

pytestmark = pytest.mark.anyio


class _Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 9, 3, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _policy(
    *,
    max_active_model_calls: int = 1,
    max_consecutive_starts: int = 1,
) -> PlatformFairnessPolicy:
    return PlatformFairnessPolicy(
        max_outstanding_per_tenant=4,
        max_active_model_calls=max_active_model_calls,
        max_consecutive_starts=max_consecutive_starts,
    )


def _pair(
    store: InMemoryTurnPermitStore,
    *,
    max_active_model_calls: int = 1,
    max_consecutive_starts: int = 1,
) -> tuple[PlatformFairness, PlatformFairness]:
    policy = _policy(
        max_active_model_calls=max_active_model_calls,
        max_consecutive_starts=max_consecutive_starts,
    )
    return (
        PlatformFairness(policy, turn_permits=store),
        PlatformFairness(policy, turn_permits=store),
    )


async def _wait_for(predicate: object, timeout: float = 2.0) -> None:
    with anyio.fail_after(timeout):
        while not predicate():  # type: ignore[operator]
            await anyio.lowlevel.checkpoint()


def test_platform_fairness_constructs_without_turn_permits() -> None:
    fairness = PlatformFairness(_policy())
    assert fairness.model_turn("alice") is not None


def test_store_and_fairness_repr_are_public_safe() -> None:
    store = InMemoryTurnPermitStore()
    fairness = PlatformFairness(_policy(), turn_permits=store)
    assert (
        "permit" not in repr(store).lower()
        or repr(store) == "InMemoryTurnPermitStore()"
    )
    assert "alice" not in repr(fairness)
    assert "alice" not in str(store)


async def test_two_workers_both_ready_principals_obtain_a_start() -> None:
    store = InMemoryTurnPermitStore()
    left, right = _pair(store)
    started: list[str] = []
    alice_release = anyio.Event()
    bob_release = anyio.Event()
    alice2_release = anyio.Event()

    async def hold(fairness: PlatformFairness, tenant: str, gate: anyio.Event) -> None:
        async with fairness.model_turn(tenant):
            started.append(tenant)
            await gate.wait()

    async with anyio.create_task_group() as tg:
        tg.start_soon(hold, left, "alice", alice_release)
        await _wait_for(lambda: started == ["alice"])
        tg.start_soon(hold, left, "alice", alice2_release)
        tg.start_soon(hold, right, "bob", bob_release)
        await anyio.lowlevel.checkpoint()
        alice_release.set()
        await _wait_for(lambda: len(started) >= 2)
        assert started[1] == "bob"
        bob_release.set()
        await _wait_for(lambda: len(started) == 3)
        assert started == ["alice", "bob", "alice"]
        alice2_release.set()


async def test_single_ready_principal_is_not_blocked() -> None:
    store = InMemoryTurnPermitStore()
    left, _right = _pair(store)
    with anyio.fail_after(1):
        async with left.model_turn("alice"):
            pass
        async with left.model_turn("alice"):
            pass


async def test_active_cap_two_allows_overlapping_principals() -> None:
    store = InMemoryTurnPermitStore()
    left, right = _pair(store, max_active_model_calls=2)
    started: list[str] = []
    alice_gate = anyio.Event()
    bob_gate = anyio.Event()

    async def hold(fairness: PlatformFairness, tenant: str, gate: anyio.Event) -> None:
        async with fairness.model_turn(tenant):
            started.append(tenant)
            await gate.wait()

    async with anyio.create_task_group() as tg:
        tg.start_soon(hold, left, "alice", alice_gate)
        tg.start_soon(hold, right, "bob", bob_gate)
        await _wait_for(lambda: set(started) == {"alice", "bob"})
        alice_gate.set()
        bob_gate.set()


async def test_active_cap_one_waits_without_stealing() -> None:
    store = InMemoryTurnPermitStore()
    left, right = _pair(store, max_active_model_calls=1)
    started: list[str] = []
    alice_gate = anyio.Event()
    bob_gate = anyio.Event()

    async def hold(fairness: PlatformFairness, tenant: str, gate: anyio.Event) -> None:
        async with fairness.model_turn(tenant):
            started.append(tenant)
            await gate.wait()

    async with anyio.create_task_group() as tg:
        tg.start_soon(hold, left, "alice", alice_gate)
        await _wait_for(lambda: started == ["alice"])
        tg.start_soon(hold, right, "bob", bob_gate)
        await anyio.sleep(0.05)
        assert started == ["alice"]
        alice_gate.set()
        await _wait_for(lambda: started == ["alice", "bob"])
        bob_gate.set()


async def test_renewal_loss_does_not_overlap_model_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _RenewalFailsOnce(InMemoryTurnPermitStore):
        def __init__(self) -> None:
            super().__init__()
            self.failed = False

        async def heartbeat(
            self, permit_id: str, holder_id: str, *, ttl: timedelta
        ) -> bool:
            if not self.failed:
                self.failed = True
                raise TurnPermitUnavailable("renewal lost")
            return await super().heartbeat(permit_id, holder_id, ttl=ttl)

    store = _RenewalFailsOnce()
    left, right = _pair(store)
    short = timedelta(milliseconds=60)
    monkeypatch.setattr(left, "_permit_ttl", short)
    monkeypatch.setattr(right, "_permit_ttl", short)
    inside = 0
    peak = 0
    events: list[tuple[str, str]] = []

    async def hold(fairness: PlatformFairness, tenant: str) -> None:
        nonlocal inside, peak
        try:
            async with fairness.model_turn(tenant):
                inside += 1
                peak = max(peak, inside)
                events.append(("enter", tenant))
                try:
                    if tenant == "alice":
                        await anyio.sleep(1)
                finally:
                    inside -= 1
                    events.append(("leave", tenant))
        except Exception:
            if ("enter", tenant) not in events:
                raise

    async with anyio.create_task_group() as tg:
        tg.start_soon(hold, left, "alice")
        await _wait_for(lambda: ("enter", "alice") in events)
        await anyio.sleep(0.3)
        tg.start_soon(hold, right, "bob")
        await _wait_for(lambda: ("enter", "bob") in events)
        bob_at = events.index(("enter", "bob"))
        alice_open = 0
        for kind, tenant in events[:bob_at]:
            if tenant != "alice":
                continue
            alice_open += 1 if kind == "enter" else -1
        assert peak == 1
        assert alice_open == 0
        await _wait_for(lambda: ("leave", "bob") in events)

    with anyio.fail_after(1):
        later = await store.take(
            "carol",
            "later",
            active_cap=1,
            consecutive_cap=1,
            ttl=timedelta(seconds=5),
        )
    assert later.holder_id == "later"
    await store.release(later.permit_id, "later")


async def test_store_error_degrades_to_local_scheduler() -> None:
    class _Boom:
        async def take(self, *args: object, **kwargs: object) -> TurnPermit:
            raise TurnPermitUnavailable("store unavailable")

        async def heartbeat(self, *args: object, **kwargs: object) -> bool:
            return False

        async def release(self, *args: object, **kwargs: object) -> None:
            return None

    fairness = PlatformFairness(_policy(), turn_permits=_Boom())  # type: ignore[arg-type]
    with anyio.fail_after(1):
        async with fairness.model_turn("alice"):
            pass


async def test_programming_error_on_take_is_not_degraded() -> None:
    class _Broken:
        async def take(self, *args: object, **kwargs: object) -> TurnPermit:
            raise TypeError("bug in store.take")

        async def heartbeat(self, *args: object, **kwargs: object) -> bool:
            return False

        async def release(self, *args: object, **kwargs: object) -> None:
            return None

    fairness = PlatformFairness(_policy(), turn_permits=_Broken())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="bug in store.take"):
        async with fairness.model_turn("alice"):
            pass


async def test_expired_permit_allows_a_later_take() -> None:
    clock = _Clock()
    store = InMemoryTurnPermitStore(clock=clock)
    first = await store.take(
        "alice",
        "w1",
        active_cap=1,
        consecutive_cap=1,
        ttl=timedelta(seconds=1),
    )
    clock.now = clock.now + timedelta(seconds=2)
    second = await store.take(
        "alice",
        "w2",
        active_cap=1,
        consecutive_cap=1,
        ttl=timedelta(seconds=1),
    )
    assert second.permit_id != first.permit_id
    assert second.holder_id == "w2"


async def test_released_permit_cannot_be_heartbeated_back() -> None:
    store = InMemoryTurnPermitStore()
    permit = await store.take(
        "alice",
        "w1",
        active_cap=1,
        consecutive_cap=1,
        ttl=timedelta(seconds=30),
    )
    await store.release(permit.permit_id, "w1")
    assert (
        await store.heartbeat(permit.permit_id, "w1", ttl=timedelta(seconds=30))
        is False
    )
    second = await store.take(
        "alice",
        "w2",
        active_cap=1,
        consecutive_cap=1,
        ttl=timedelta(seconds=30),
    )
    assert second.holder_id == "w2"


async def test_postgres_two_workers_both_ready_principals_obtain_a_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("psycopg")
    from loopplane.fairness_postgres import PostgresTurnPermitStore
    from tests import fairness_pg_stub

    fairness_pg_stub.patch_psycopg(monkeypatch)
    conninfo = f"postgresql://stub/{tmp_path}-fair"
    store = PostgresTurnPermitStore(conninfo)
    policy = _policy()
    left = PlatformFairness(policy, turn_permits=store)
    right = PlatformFairness(policy, turn_permits=store)
    started: list[str] = []
    alice_release = anyio.Event()
    bob_release = anyio.Event()
    alice2_release = anyio.Event()

    async def hold(fairness: PlatformFairness, tenant: str, gate: anyio.Event) -> None:
        async with fairness.model_turn(tenant):
            started.append(tenant)
            await gate.wait()

    async with anyio.create_task_group() as tg:
        tg.start_soon(hold, left, "alice", alice_release)
        await _wait_for(lambda: started == ["alice"])
        tg.start_soon(hold, left, "alice", alice2_release)
        tg.start_soon(hold, right, "bob", bob_release)
        # The store registers a waiter in a worker thread, so bob is ready only
        # once his wait is stored; before that, a second alice turn is correct.
        await _wait_for(lambda: "bob" in fairness_pg_stub.waiting_principals(conninfo))
        alice_release.set()
        await _wait_for(lambda: len(started) >= 2)
        assert started[1] == "bob"
        bob_release.set()
        await _wait_for(lambda: len(started) == 3)
        assert started == ["alice", "bob", "alice"]
        alice2_release.set()


async def test_postgres_store_take_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("psycopg")
    from loopplane.fairness_postgres import PostgresTurnPermitStore
    from tests import fairness_pg_stub

    fairness_pg_stub.patch_psycopg(monkeypatch)
    store = PostgresTurnPermitStore(f"postgresql://stub/{tmp_path}")
    left = await store.take(
        "alice", "w1", active_cap=1, consecutive_cap=1, ttl=timedelta(seconds=30)
    )
    await store.release(left.permit_id, "w1")
    right = await store.take(
        "alice", "w2", active_cap=1, consecutive_cap=1, ttl=timedelta(seconds=30)
    )
    assert right.holder_id == "w2"


@pytest.fixture(params=["in memory", "postgres"])
def store(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TurnPermitStore:
    if request.param == "in memory":
        return InMemoryTurnPermitStore()
    pytest.importorskip("psycopg")
    from loopplane.fairness_postgres import PostgresTurnPermitStore
    from tests import fairness_pg_stub

    fairness_pg_stub.patch_psycopg(monkeypatch)
    return PostgresTurnPermitStore(f"postgresql://stub/{tmp_path}-own")


async def _take_of_two(store: TurnPermitStore) -> TurnPermit:
    return await store.take(
        "alice", "w1", active_cap=2, consecutive_cap=1, ttl=timedelta(seconds=30)
    )


async def test_two_turns_of_one_tenant_and_worker_have_a_permit_each(
    store: TurnPermitStore,
) -> None:
    first = await _take_of_two(store)
    second = await _take_of_two(store)
    assert first.permit_id != second.permit_id

    with anyio.move_on_after(0.2) as third:
        await _take_of_two(store)
    assert third.cancelled_caught, "a third turn started although the cap is 2"

    await store.release(first.permit_id, "w1")
    assert await store.heartbeat(second.permit_id, "w1", ttl=timedelta(seconds=30))


async def test_a_waiting_turn_takes_the_permit_that_it_was_granted(
    store: TurnPermitStore,
) -> None:
    held = [await _take_of_two(store), await _take_of_two(store)]
    granted: list[TurnPermit] = []

    async def wait() -> None:
        granted.append(await _take_of_two(store))

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(wait)
            tasks.start_soon(wait)
            await anyio.sleep(0.1)
            assert granted == []
            for permit in held:
                await store.release(permit.permit_id, "w1")

        assert len({permit.permit_id for permit in [*held, *granted]}) == 4
        for permit in granted:
            await store.release(permit.permit_id, "w1")
        # Nothing is left behind: both places are free again.
        for _ in range(2):
            await _take_of_two(store)


@pytest.fixture
def conninfo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    pytest.importorskip("psycopg")
    from tests import fairness_pg_stub

    fairness_pg_stub.patch_psycopg(monkeypatch)
    return f"postgresql://stub/{tmp_path}-killed"


async def _leave_waits_of_a_killed_worker(
    conninfo: str, count: int, holder: str = "killed worker"
) -> None:
    """Waits that nobody takes back, as after a kill."""
    from loopplane.fairness_postgres import PostgresTurnPermitStore
    from tests import fairness_pg_stub

    store = PostgresTurnPermitStore(conninfo)
    before = len(fairness_pg_stub.waiting_principals(conninfo))
    store._cancel_waiter_sync = lambda waiter_id: None  # type: ignore[method-assign]
    async with anyio.create_task_group() as tasks:
        for _ in range(count):
            tasks.start_soon(_take, store, "killed", holder)
        await _wait_for(
            lambda: len(fairness_pg_stub.waiting_principals(conninfo)) == before + count
        )
        tasks.cancel_scope.cancel()
    left = fairness_pg_stub.waiting_principals(conninfo)
    assert left == ["killed"] * (before + count)


async def _take(store: TurnPermitStore, principal: str, holder: str) -> TurnPermit:
    return await store.take(
        principal, holder, active_cap=1, consecutive_cap=9, ttl=timedelta(seconds=30)
    )


async def test_waits_of_a_killed_worker_hold_up_the_others_only_once(
    conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from loopplane import fairness_postgres

    monkeypatch.setattr(fairness_postgres, "_CLAIM_SECONDS", 0.5, raising=False)
    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    running = await _take(store, "alice", "w1")
    await _leave_waits_of_a_killed_worker(conninfo, 8)
    await store.release(running.permit_id, "w1")

    with anyio.fail_after(2):  # 8 waits, one after the other, would take 4 seconds
        permit = await _take(store, "bob", "w2")
    assert permit.principal_id == "bob"


async def test_the_waits_of_a_second_killed_worker_are_short_too(
    conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second one gets its permit from a turn that asks, not from a release."""
    from loopplane import fairness_postgres

    monkeypatch.setattr(fairness_postgres, "_CLAIM_SECONDS", 0.3)
    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    running = await _take(store, "alice", "w1")
    await _leave_waits_of_a_killed_worker(conninfo, 1, "killed one")
    await _leave_waits_of_a_killed_worker(conninfo, 1, "killed two")
    await store.release(running.permit_id, "w1")

    with anyio.fail_after(3):
        permit = await _take(store, "bob", "w2")
    assert permit.principal_id == "bob"


async def test_a_granted_place_waits_15_seconds_for_its_turn(conninfo: str) -> None:
    """Living turns took up to 13 seconds when 40 of them waited."""
    from loopplane import fairness_postgres
    from tests import fairness_pg_stub

    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    running = await _take(store, "alice", "w1")
    await _leave_waits_of_a_killed_worker(conninfo, 1)
    before = datetime.now(UTC)
    await store.release(running.permit_id, "w1")
    after = datetime.now(UTC)
    (ends,) = fairness_pg_stub.permit_ends(conninfo).values()
    claim = timedelta(seconds=15)
    assert before + claim <= ends <= after + claim


async def test_a_permit_that_was_waited_for_has_its_whole_time(
    conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from loopplane import fairness_postgres
    from tests import fairness_pg_stub

    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    running = await _take(store, "alice", "w1")
    granted: list[TurnPermit] = []

    async def wait() -> None:
        granted.append(await _take(store, "bob", "w2"))

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(wait)
            await _wait_for(lambda: fairness_pg_stub.waiting_principals(conninfo))
            await store.release(running.permit_id, "w1")
    left = granted[0].expires_at - datetime.now(UTC)
    assert left > timedelta(seconds=20)
    stored = fairness_pg_stub.permit_ends(conninfo)
    assert stored == {granted[0].permit_id: granted[0].expires_at}


async def test_a_wait_of_0_10_3_gets_its_whole_time_at_once(conninfo: str) -> None:
    """That version does not make the time longer when it takes the permit."""
    import threading

    from loopplane import fairness_postgres
    from tests import fairness_pg_stub

    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    running = await _take(store, "alice", "w1")
    now = datetime.now(UTC)
    with pytest.raises(fairness_postgres._WouldWait):
        store._take_once_sync(
            "0" * 32, "bob", "w2", 1, 1, timedelta(seconds=30), now, threading.Event()
        )
    await store.release(running.permit_id, "w1")
    ends = fairness_pg_stub.permit_ends(conninfo)
    assert ends["0" * 32] - now > timedelta(seconds=20)


async def test_a_live_wait_that_was_dropped_gets_its_place_back(
    conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from loopplane import fairness_postgres
    from tests import fairness_pg_stub

    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    running = await _take(store, "alice", "w1")
    asked = datetime.now(UTC)

    def ask(waiter_id: str, principal: str, holder: str, at: datetime) -> None:
        with pytest.raises(fairness_postgres._WouldWait):
            store._take_once_sync(
                waiter_id,
                principal,
                holder,
                1,
                9,
                timedelta(seconds=30),
                at,
                threading.Event(),
            )

    ask("z-first", "bob", "w2", asked)
    ask("a-second", "carol", "w3", asked + timedelta(milliseconds=1))
    store._cancel_waiter_sync("z-first")
    assert fairness_pg_stub.waiting_principals(conninfo) == ["carol"]
    ask("z-first", "bob", "w2", asked)
    await store.release(running.permit_id, "w1")
    assert "z-first" in fairness_pg_stub.permit_ends(conninfo)


async def test_a_renewal_waits_for_a_turn_that_asks(conninfo: str) -> None:
    """A turn that asks writes all permits anew. A renewal meanwhile must not miss its
    own: the running turn would be stopped."""
    import threading

    from loopplane.fairness_postgres import PostgresTurnPermitStore
    from tests import fairness_pg_stub

    store = PostgresTurnPermitStore(conninfo)
    permit = await _take(store, "alice", "w1")
    writing = threading.Event()
    renewed: list[bool] = []

    def ask() -> None:
        connection = store._connect()
        with connection.transaction():
            book = store._load_book(connection)
            writing.set()
            threading.Event().wait(0.2)  # the renewal comes now
            store._save_book(connection, book)

    async def renew() -> None:
        await anyio.to_thread.run_sync(writing.wait)
        renewed.append(
            await store.heartbeat(permit.permit_id, "w1", ttl=timedelta(seconds=30))
        )

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(anyio.to_thread.run_sync, ask)
            tasks.start_soon(renew)
    assert renewed == [True]
    assert fairness_pg_stub.permit_ends(conninfo)[permit.permit_id] > permit.expires_at


@pytest.mark.parametrize("running", [True, False])
async def test_a_connection_that_went_dead_is_given_up(
    conninfo: str, monkeypatch: pytest.MonkeyPatch, running: bool
) -> None:
    """The database cannot tell a worker that it lost. A running turn must end before
    its permit does, and a turn that asks must not wait without end."""
    import threading

    from loopplane import fairness_permits, fairness_postgres
    from loopplane.fairness_permits import TurnPermitRenewalLost, hold_turn
    from tests import fairness_pg_stub

    dead = threading.Event()
    over = threading.Event()
    execute = fairness_pg_stub._FakeConnection.execute

    def answer(self: object, sql: str, params: object = None) -> object:
        if dead.is_set():
            over.wait(10)
        return execute(self, sql, params)  # type: ignore[arg-type]

    monkeypatch.setattr(fairness_pg_stub._FakeConnection, "execute", answer)
    monkeypatch.setattr(fairness_permits, "_GIVE_UP_SECONDS", 0.2)
    store = fairness_postgres.PostgresTurnPermitStore(conninfo)
    turn = hold_turn(
        store,
        "alice",
        "w1",
        active_cap=1,
        consecutive_cap=9,
        ttl=timedelta(seconds=1.5),
    )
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
                assert fairness_pg_stub.permit_ends(conninfo) == {}
    finally:
        over.set()


def test_a_failed_renewal_ends_the_turn_before_its_permit() -> None:
    from loopplane import fairness_permits

    ttl = PlatformFairness(_policy())._permit_ttl.total_seconds()
    assert fairness_permits._GIVE_UP_SECONDS < ttl * 2 / 3


def test_postgres_dsn_is_never_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("psycopg")
    from loopplane.fairness_postgres import PostgresTurnPermitStore
    from tests import fairness_pg_stub

    fairness_pg_stub.patch_psycopg(monkeypatch)
    dsn = "postgresql://user:do-not-echo-pw@host/db"
    store = PostgresTurnPermitStore(dsn)
    assert "do-not-echo-pw" not in repr(store)
    assert "do-not-echo-pw" not in str(store)


def test_postgres_requires_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "psycopg":
            raise ImportError("simulated: psycopg not installed")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)
    from loopplane.fairness_postgres import PostgresTurnPermitStore

    with pytest.raises(RuntimeError, match=r"loopplane\[postgres\]"):
        PostgresTurnPermitStore("postgresql://x/db")
