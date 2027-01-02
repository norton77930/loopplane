"""Cluster turn-permit stores (086; ADR 0021). Injected into PlatformFairness."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import anyio
import anyio.lowlevel

# How long giving something back to a store may take. What a store that hangs still
# holds after that ends with its TTL.
_RELEASE_SECONDS = 2.0
# The next limits are for the two stores in Postgres.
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


class TurnPermitUnavailable(Exception):
    """Cluster turn store could not confirm a permit. Callers may degrade."""


class TurnPermitRenewalLost(Exception):
    """A held permit could not be renewed. The in-flight body must stop."""


@dataclass(frozen=True)
class TurnPermit:
    permit_id: str
    principal_id: str
    holder_id: str
    expires_at: datetime


class TurnPermitStore(Protocol):
    async def take(
        self,
        principal_id: str,
        holder_id: str,
        *,
        active_cap: int,
        consecutive_cap: int,
        ttl: timedelta,
    ) -> TurnPermit: ...

    async def heartbeat(
        self, permit_id: str, holder_id: str, *, ttl: timedelta
    ) -> bool: ...

    async def release(self, permit_id: str, holder_id: str) -> None: ...


@dataclass
class PermitWaiter:
    waiter_id: str
    principal_id: str
    holder_id: str
    active_cap: int
    consecutive_cap: int
    ttl: timedelta
    event: anyio.Event | None = None
    permit: TurnPermit | None = None
    enqueued_at: datetime | None = None


@dataclass
class PermitBook:
    permits: dict[str, TurnPermit] = field(default_factory=dict)
    waiters: list[PermitWaiter] = field(default_factory=list)
    last_started: str | None = None
    consecutive: int = 0


def schedule(book: PermitBook, now: datetime) -> None:
    """Grant fair-next waiters into permits. Shared by in-memory and Postgres."""

    expired = [
        permit_id
        for permit_id, permit in book.permits.items()
        if permit.expires_at <= now
    ]
    for permit_id in expired:
        book.permits.pop(permit_id, None)
    while book.waiters:
        index = _next_index(book)
        waiter = book.waiters[index]
        if len(book.permits) >= waiter.active_cap:
            return
        book.waiters.pop(index)
        permit = TurnPermit(
            # So that a wait that was given up finds what it was granted.
            permit_id=waiter.waiter_id,
            principal_id=waiter.principal_id,
            holder_id=waiter.holder_id,
            expires_at=now + waiter.ttl,
        )
        book.permits[permit.permit_id] = permit
        if waiter.principal_id == book.last_started:
            book.consecutive += 1
        else:
            book.last_started = waiter.principal_id
            book.consecutive = 1
        waiter.permit = permit
        if waiter.event is not None:
            waiter.event.set()


def _next_index(book: PermitBook) -> int:
    if (
        book.last_started is not None
        and book.waiters
        and book.consecutive >= book.waiters[0].consecutive_cap
    ):
        for index, waiter in enumerate(book.waiters):
            if waiter.principal_id != book.last_started:
                return index
    return 0


def _limit_time(connection: Any) -> None:
    """Limit this transaction; comes before its lock. Set here, the two limits need no
    ``options``, which would replace those of the caller's conninfo."""

    connection.execute(
        "SELECT set_config('idle_in_transaction_session_timeout', %s, true), "
        "set_config('statement_timeout', %s, true)",
        (f"{_IDLE_SECONDS}s", f"{_STATEMENT_SECONDS}s"),
    )


async def _call[T](work: Callable[..., T], *args: Any) -> T:
    """Run ``work`` in a thread, which is left behind when it takes too long."""

    try:
        with anyio.fail_after(_GIVE_UP_SECONDS):
            return await anyio.to_thread.run_sync(work, *args, abandon_on_cancel=True)
    except TimeoutError as exc:
        raise TurnPermitUnavailable from exc


async def _give_back(work: Callable[[], Awaitable[None]]) -> None:
    """Run ``work`` to its end also in a cancelled task, but for a limited time. That
    it fails or hangs changes nothing for the caller."""

    async def limited() -> None:
        with anyio.move_on_after(_RELEASE_SECONDS), suppress(Exception):
            await work()

    # In a task of its own: a shield does not keep out ``Task.cancel``, which would
    # cut the release off. It goes on here once the release is done.
    giving = asyncio.ensure_future(limited())
    cancelled: asyncio.CancelledError | None = None
    with anyio.CancelScope(shield=True):
        while not giving.done():
            try:
                await asyncio.wait([giving])
            except asyncio.CancelledError as exc:
                cancelled = exc
    if cancelled is not None:
        raise cancelled


@asynccontextmanager
async def _held(
    renew: Callable[[], Awaitable[None]], release: Callable[[], Awaitable[None]]
) -> AsyncIterator[None]:
    """Hold a permit around the body, and end the body when ``renew`` raises.

    The shape of ``AdmissionCoordinator.hold`` (085): an error of the body leaves as
    it is and wins over one of ``renew``, and neither leaves as the ``ExceptionGroup``
    a task group makes of it. A body that got to its end has not failed."""

    task = asyncio.current_task()
    assert task is not None
    cancelled_before = task.cancelling()
    failed: Exception | None = None
    lost: Exception | None = None
    completed = False

    async def keep() -> None:
        nonlocal lost
        try:
            await renew()
        except Exception as exc:
            lost = exc
            tg.cancel_scope.cancel()

    try:
        async with anyio.create_task_group() as tg:
            tg.start_soon(keep)
            try:
                yield
                completed = True
            except Exception as exc:
                failed = exc
            finally:
                tg.cancel_scope.cancel()
        # Someone else may have cancelled this task just when the scope above did. The
        # scope takes that for its own, as in the gateway's ``_stop_on_cancel``.
        if task.cancelling() > cancelled_before:
            await anyio.lowlevel.checkpoint_if_cancelled()
            raise asyncio.CancelledError
        if failed is not None:
            raise failed
        if lost is not None and not completed:
            raise lost
    finally:
        await _give_back(release)


async def _heartbeat_loop(
    store: TurnPermitStore,
    permit: TurnPermit,
    holder_id: str,
    ttl: timedelta,
) -> None:
    interval = max(ttl / 3, timedelta(milliseconds=20))
    while True:
        await anyio.sleep(interval.total_seconds())
        try:
            alive = await store.heartbeat(permit.permit_id, holder_id, ttl=ttl)
        except TurnPermitUnavailable as exc:
            raise TurnPermitRenewalLost("turn permit renewal lost") from exc
        if not alive:
            raise TurnPermitRenewalLost("turn permit renewal lost")


@asynccontextmanager
async def hold_turn(
    store: TurnPermitStore,
    principal_id: str,
    holder_id: str,
    *,
    active_cap: int,
    consecutive_cap: int,
    ttl: timedelta,
) -> AsyncIterator[TurnPermit]:
    """Take, heartbeat, release. The 085 hold() shape for turn permits."""

    permit = await store.take(
        principal_id,
        holder_id,
        active_cap=active_cap,
        consecutive_cap=consecutive_cap,
        ttl=ttl,
    )
    async with _held(
        renew=lambda: _heartbeat_loop(store, permit, holder_id, ttl),
        release=lambda: store.release(permit.permit_id, holder_id),
    ):
        yield permit


class InMemoryTurnPermitStore:
    """Process-lifetime turn permits. Tests share one instance across workers.

    The book changes only in code without an ``await``, as in ``PlatformFairness``.
    """

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._book = PermitBook()

    def __repr__(self) -> str:
        return "InMemoryTurnPermitStore()"

    def __str__(self) -> str:
        return "InMemoryTurnPermitStore()"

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
        await anyio.lowlevel.checkpoint()  # a cancelled task takes nothing
        waiter = PermitWaiter(
            waiter_id=uuid.uuid4().hex,
            principal_id=principal_id,
            holder_id=holder_id,
            active_cap=active_cap,
            consecutive_cap=consecutive_cap,
            ttl=ttl,
            event=anyio.Event(),
        )
        self._book.waiters.append(waiter)
        schedule(self._book, self._clock())
        try:
            while waiter.permit is None:
                await waiter.event.wait()  # type: ignore[union-attr]
            return waiter.permit
        except BaseException:
            if waiter.permit is not None:
                self._book.permits.pop(waiter.permit.permit_id, None)
            else:
                with suppress(ValueError):
                    self._book.waiters.remove(waiter)
            schedule(self._book, self._clock())
            raise

    async def heartbeat(
        self, permit_id: str, holder_id: str, *, ttl: timedelta
    ) -> bool:
        permit = self._book.permits.get(permit_id)
        if permit is None or permit.holder_id != holder_id:
            return False
        now = self._clock()
        if permit.expires_at <= now:
            self._book.permits.pop(permit_id, None)
            schedule(self._book, now)
            return False
        self._book.permits[permit_id] = replace(permit, expires_at=now + ttl)
        return True

    async def release(self, permit_id: str, holder_id: str) -> None:
        permit = self._book.permits.get(permit_id)
        if permit is None or permit.holder_id != holder_id:
            return
        self._book.permits.pop(permit_id, None)
        schedule(self._book, self._clock())
