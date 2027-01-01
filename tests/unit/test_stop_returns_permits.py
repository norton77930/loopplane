"""Stop or a cancelled task gives back what the fairness gate lent it."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import anyio
import anyio.lowlevel
import pytest

from loopplane import fairness_permits
from loopplane.fairness import (
    InMemoryTurnPermitStore,
    PlatformFairness,
    PlatformFairnessGate,
    PlatformFairnessPolicy,
    TurnPermitUnavailable,
)
from loopplane.fairness_permits import TurnPermitRenewalLost, TurnPermitStore
from loopplane.fairness_weighted import (
    WeightedInMemoryTurnPermitStore,
    WeightedPlatformFairness,
    WeightedTurnPolicy,
)

pytestmark = pytest.mark.anyio

_LIMIT = 5  # seconds; only a wait that never ends takes them
_TTL = timedelta(seconds=60)
_POLICY = PlatformFairnessPolicy(max_outstanding_per_tenant=1)
_WEIGHTED = WeightedTurnPolicy({}, active_cap=1, consecutive_cap=1)
_STORES = ["cluster", "weighted", "postgres", "weighted postgres"]


def _store(name: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    if name == "cluster":
        return InMemoryTurnPermitStore()
    if name == "weighted":
        return WeightedInMemoryTurnPermitStore(_WEIGHTED)
    if name == "postgres":
        pytest.importorskip("psycopg")
        from loopplane.fairness_postgres import PostgresTurnPermitStore
        from tests import fairness_pg_stub

        monkeypatch.setattr(fairness_pg_stub, "_STORES", {})
        fairness_pg_stub.patch_psycopg(monkeypatch)
        return PostgresTurnPermitStore("stub")
    from loopplane import fairness_weighted_postgres
    from tests.weighted_pg_stub import Database

    database = Database()
    monkeypatch.setattr(
        fairness_weighted_postgres, "_require_psycopg", lambda: database
    )
    return fairness_weighted_postgres.WeightedPostgresTurnPermitStore(
        "stub", policy=_WEIGHTED
    )


def _gate(name: str, store: Any) -> PlatformFairnessGate:
    if name.startswith("weighted"):
        return WeightedPlatformFairness(_POLICY, turn_permits=store)
    return PlatformFairness(_POLICY, turn_permits=store)


@pytest.fixture(params=_STORES)
def named_store(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, Any]:
    return request.param, _store(request.param, monkeypatch)


@pytest.fixture(params=["local", *_STORES])
def gates(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Any]:
    """The gates of two workers: what one waits for is held by the other."""
    if request.param == "local":
        gate = PlatformFairness(_POLICY)
        return gate, gate
    store = _store(request.param, monkeypatch)
    return _gate(request.param, store), _gate(request.param, store)


@pytest.fixture
def gate(gates: tuple[Any, Any]) -> PlatformFairnessGate:
    return gates[1]


def _waiters(gate: Any) -> Any:
    """The waiters in the queue behind ``gate``."""
    store = getattr(gate, "_turn_permits", None) or getattr(gate, "_store", None)
    if store is None:
        return gate._waiters
    if hasattr(store, "_book"):
        return store._book.waiters
    if hasattr(store, "_driver"):
        return json.loads(store._driver.row[1])["waiters"]
    from tests import fairness_pg_stub

    return fairness_pg_stub.waiting_principals("stub")


async def _queued(gate: Any) -> None:
    while not _waiters(gate):
        await anyio.sleep(0.001)


async def _next_turn(gate: PlatformFairnessGate) -> None:
    """Works only when no permit and no waiter was left behind."""
    with anyio.fail_after(_LIMIT):
        async with gate.model_turn("next"):
            pass


async def _take(store: TurnPermitStore, tenant: str, holder: str) -> Any:
    return await store.take(
        tenant, holder, active_cap=1, consecutive_cap=1, ttl=timedelta(seconds=60)
    )


# --- a cancelled task ----------------------------------------------------------


async def test_a_cancelled_turn_gives_its_permit_back(
    gate: PlatformFairnessGate,
) -> None:
    with anyio.fail_after(_LIMIT), anyio.CancelScope() as scope:
        async with gate.model_turn("a"):
            scope.cancel()
            await anyio.sleep_forever()

    await _next_turn(gate)


async def test_a_cancelled_wait_ends_at_once_and_leaves_nothing(
    gates: tuple[Any, Any],
) -> None:
    other, gate = gates

    async def wait(scope: anyio.CancelScope, ended: anyio.Event) -> None:
        with scope:
            async with gate.model_turn("b"):
                raise AssertionError("the permit is not free")
        ended.set()

    scope, ended = anyio.CancelScope(), anyio.Event()
    with anyio.fail_after(_LIMIT):
        async with anyio.create_task_group() as tasks:
            async with other.model_turn("a"):
                tasks.start_soon(wait, scope, ended)
                await _queued(gate)
                scope.cancel()
                await ended.wait()

    await _next_turn(gate)


@pytest.mark.parametrize("how", ["scope", "task"])
async def test_a_wait_cancelled_around_the_grant_leaves_nothing(
    gates: tuple[Any, Any], how: str
) -> None:
    other, gate = gates
    for moment in range(20):
        scope, go_on = anyio.CancelScope(), anyio.Event()
        inside = anyio.Event()

        async def hold(inside: anyio.Event = inside, go: anyio.Event = go_on) -> None:
            async with other.model_turn("a"):
                inside.set()
                await go.wait()

        async def wait(scope: anyio.CancelScope = scope) -> None:
            with scope:
                async with gate.model_turn("b"):
                    await anyio.sleep_forever()

        with anyio.fail_after(_LIMIT):
            holder = asyncio.ensure_future(hold())
            await inside.wait()
            waiter = asyncio.ensure_future(wait())
            await _queued(gate)
            go_on.set()
            for _ in range(moment):
                await asyncio.sleep(0)
            if how == "scope":
                scope.cancel()
            else:
                waiter.cancel()
            await asyncio.wait([holder, waiter])
        assert waiter.cancelled() == (how == "task")

        await _next_turn(gate)


@pytest.mark.parametrize("name", ["cluster", "weighted"])
async def test_a_take_cancelled_at_the_grant_leaves_nothing(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(name, monkeypatch)
    with anyio.fail_after(_LIMIT):
        first = await _take(store, "a", "one")
        waiting = asyncio.ensure_future(_take(store, "b", "two"))
        while not store._book.waiters:
            await asyncio.sleep(0)
        await store.release(first.permit_id, "one")
        waiting.cancel()
        await asyncio.wait([waiting])
        assert waiting.cancelled()
        assert (await _take(store, "c", "three")).principal_id == "c"


@pytest.mark.parametrize("name", ["cluster", "weighted"])
async def test_a_cancelled_task_can_still_release(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(name, monkeypatch)
    with anyio.fail_after(_LIMIT):
        permit = await _take(store, "a", "one")
        with anyio.CancelScope() as scope:
            scope.cancel()
            await store.release(permit.permit_id, "one")
        assert (await _take(store, "b", "two")).principal_id == "b"


@pytest.mark.parametrize("name", ["local", "weighted"])
async def test_a_cancelled_run_gives_its_admission_back(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = None if name == "local" else _store(name, monkeypatch)
    gate = _gate(name, store)
    with anyio.fail_after(_LIMIT):
        with anyio.CancelScope() as scope:
            async with gate.admit("a"):
                scope.cancel()
                await anyio.sleep_forever()
        async with gate.admit("a"):
            pass


# --- a store that hangs or fails -----------------------------------------------


async def _fails(*_args: object) -> None:
    raise OSError("the store is gone")


@pytest.mark.parametrize("cancelled", [False, True])
async def test_a_release_that_hangs_is_given_up(
    named_store: tuple[str, Any], monkeypatch: pytest.MonkeyPatch, cancelled: bool
) -> None:
    monkeypatch.setattr(fairness_permits, "_RELEASE_SECONDS", 0.01, raising=False)
    name, store = named_store
    waited_for = False

    async def hang(*_args: object) -> None:
        nonlocal waited_for
        await anyio.sleep(2 * _LIMIT)
        waited_for = True

    monkeypatch.setattr(store, "release", hang)
    gate = _gate(name, store)

    with anyio.fail_after(_LIMIT), anyio.CancelScope() as scope:
        async with gate.model_turn("a"):
            if cancelled:
                scope.cancel()
                await anyio.sleep_forever()

    assert scope.cancelled_caught == cancelled
    assert not waited_for


class _Blocked:
    """Holds the first call of a store's worker-thread function at its start."""

    def __init__(
        self, store: Any, function: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._work = getattr(store, function)
        self._calls = 0
        self.entered = threading.Event()
        self.go_on = threading.Event()
        self.done = threading.Event()
        monkeypatch.setattr(store, function, self)

    def __call__(self, *args: Any) -> Any:
        self._calls += 1
        if self._calls > 1:
            return self._work(*args)
        self.entered.set()
        try:
            self.go_on.wait(4 * _LIMIT)
            return self._work(*args)
        finally:
            self.done.set()


@asynccontextmanager
async def _unblocked_later(blocked: _Blocked) -> AsyncIterator[None]:
    try:
        yield
    finally:
        blocked.go_on.set()


async def _until(event: threading.Event) -> None:
    while not event.is_set():
        await anyio.sleep(0.001)


@pytest.mark.parametrize(
    ("name", "function"),
    [("postgres", "_release_sync"), ("weighted postgres", "_mutate_sync")],
)
async def test_a_database_that_hangs_does_not_hold_a_release(
    name: str, function: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fairness_permits, "_RELEASE_SECONDS", 0.01, raising=False)
    store = _store(name, monkeypatch)
    gate = _gate(name, store)
    ended = anyio.Event()

    async def turn() -> None:
        async with gate.model_turn("a"):
            blocked.append(_Blocked(store, function, monkeypatch))
        ended.set()

    blocked: list[_Blocked] = []
    with anyio.fail_after(4 * _LIMIT):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(turn)
            with anyio.move_on_after(_LIMIT):
                await ended.wait()
            given_up = ended.is_set()
            blocked[0].go_on.set()
    assert given_up


@pytest.mark.parametrize("how", ["scope", "task"])
@pytest.mark.parametrize(
    ("name", "function"),
    [("postgres", "_take_once_sync"), ("weighted postgres", "_mutate_sync")],
)
async def test_a_database_that_hangs_does_not_hold_a_cancelled_wait(
    name: str, function: str, how: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(name, monkeypatch)
    gate = _gate(name, store)
    blocked = _Blocked(store, function, monkeypatch)
    scope = anyio.CancelScope()

    async def turn() -> None:
        with scope:
            async with gate.model_turn("a"):
                await anyio.sleep_forever()

    with anyio.fail_after(4 * _LIMIT):
        async with _unblocked_later(blocked):
            run = asyncio.ensure_future(turn())
            await _until(blocked.entered)
            if how == "scope":
                scope.cancel()
            else:
                run.cancel()
            done, _ = await asyncio.wait([run], timeout=_LIMIT)
            assert done
        # The call that was left behind comes to its end and takes nothing.
        await _until(blocked.done)
        await asyncio.wait([run])
    await _next_turn(gate)


# --- what arrives at the caller ------------------------------------------------


@pytest.mark.parametrize("release", [None, _fails])
@pytest.mark.parametrize(
    "error",
    [
        ValueError("own"),
        TurnPermitUnavailable("own"),
        ExceptionGroup("own", [ValueError("one")]),
    ],
    ids=lambda error: type(error).__name__,
)
async def test_an_error_of_the_body_arrives_as_it_is(
    named_store: tuple[str, Any],
    error: Exception,
    release: Callable[..., Awaitable[None]] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name, store = named_store
    if release is not None:
        monkeypatch.setattr(store, "release", release)
    gate = _gate(name, store)

    with anyio.fail_after(_LIMIT), pytest.raises(type(error)) as caught:
        async with gate.model_turn("a"):
            raise error

    assert caught.value is error


class _LostPermits(InMemoryTurnPermitStore):
    def __init__(self) -> None:
        super().__init__()
        self.asked = anyio.Event()

    async def heartbeat(
        self, permit_id: str, holder_id: str, *, ttl: timedelta
    ) -> bool:
        self.asked.set()
        return False


def _losing_gate(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, _LostPermits]:
    store = _LostPermits()
    gate = PlatformFairness(_POLICY, turn_permits=store)
    monkeypatch.setattr(gate, "_permit_ttl", timedelta(milliseconds=60))
    return gate, store


async def test_a_lost_renewal_ends_the_body_with_its_own_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, _ = _losing_gate(monkeypatch)
    with anyio.fail_after(_LIMIT), pytest.raises(TurnPermitRenewalLost):
        async with gate.model_turn("a"):
            await anyio.sleep_forever()


async def test_a_body_that_got_to_its_end_has_not_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, store = _losing_gate(monkeypatch)
    async with gate.model_turn("a"):
        with anyio.fail_after(_LIMIT, shield=True):
            await store.asked.wait()


@pytest.mark.parametrize("seconds", [0, 60])
async def test_a_cancellation_from_outside_is_not_lost(
    named_store: tuple[str, Any], monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    """Also not when it comes together with the end of the limit for a release."""
    monkeypatch.setattr(fairness_permits, "_RELEASE_SECONDS", seconds, raising=False)
    name, store = named_store
    release = store.release

    async def slowly(permit_id: str, holder_id: str) -> None:
        with anyio.CancelScope(shield=seconds == 0):
            for _ in range(3):
                await asyncio.sleep(0)
            await release(permit_id, holder_id)
        await anyio.lowlevel.checkpoint()

    monkeypatch.setattr(store, "release", slowly)
    for moment in range(16):
        gate, go_on, inside = _gate(name, store), anyio.Event(), anyio.Event()

        async def turn(
            gate: PlatformFairnessGate = gate,
            go_on: anyio.Event = go_on,
            inside: anyio.Event = inside,
        ) -> None:
            async with gate.model_turn("a"):
                inside.set()
                await go_on.wait()
            await anyio.sleep_forever()  # the run would go on

        with anyio.fail_after(_LIMIT):
            run = asyncio.ensure_future(turn())
            await inside.wait()
            go_on.set()
            for _ in range(moment):
                await asyncio.sleep(0)
            run.cancel()
            await asyncio.wait([run])
        assert run.cancelled()
