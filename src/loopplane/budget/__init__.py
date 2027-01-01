"""USD budget enforcement (spec 055; gap G22 Phase B; ADR 0005).

Builds on 053's pure pricing (``loopplane.pricing``) to enforce per-message /
per-session USD caps INSIDE the Agent Loop turn cycle — the only place ``TokenUsage``
exists (on ``TurnEnd``). A :class:`BudgetChecker` accumulates a run's USD cost from each
turn's usage and reports when a cap is crossed; the loop then terminates with the
``budget-exceeded`` reason after the crossing turn (USD is knowable only post-turn, so
spend is bounded to ≈ cap + one turn). A later run whose per-session or monthly cap is
already crossed is refused before its first model call (:meth:`BudgetChecker.used_up`).
Child runs count towards the totals of the run that started them
(:meth:`BudgetChecker.for_child`; ADR 0034).

**Default-off**: with no caps configured no ``BudgetChecker`` is built, the loop's
optional collaborator stays ``None``, and the runtime is byte-identical. **Fail-soft**:
an unpriced model (``PricingTable.cost`` → ``None``) is NOT enforced for that turn (a
diagnostic is emitted), never a crash or a guessed price. Exact
:class:`decimal.Decimal` money. The durable per-user-monthly ledger (Phase C) is
deferred (ADR 0005 D7).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

import anyio
import anyio.lowlevel
from anyio import to_thread

from loopplane.ledger import UsdLedger
from loopplane.model.boundary import TokenUsage
from loopplane.pricing import PricingTable

__all__ = ["BudgetPostureSnapshot", "UsdBudgetCaps", "BudgetChecker"]


# How long a run waits for the ledger before its first turn. A ledger that hangs must
# not hold the answer back: the run goes on as with one that raises (ADR 0010 D9).
_LEDGER_READ_SECONDS = 5.0
# How long a run waits for the ledger to take the cost of a turn, and how much longer
# once it is stopped. The write may still land after that.
_LEDGER_WRITE_SECONDS = 5.0
_LEDGER_SECONDS_AFTER_STOP = 1.0


async def _shorten(limit: anyio.CancelScope, stopped: anyio.Event) -> None:
    """Once the run is stopped, leave a write that is under way only a moment."""
    await stopped.wait()
    soon = anyio.current_time() + _LEDGER_SECONDS_AFTER_STOP
    limit.deadline = min(limit.deadline, soon)


def _utc_month_now() -> str:
    """The current UTC calendar month as a ``YYYY-MM`` string (063; ADR 0010)."""
    return datetime.now(UTC).strftime("%Y-%m")


@dataclass(frozen=True)
class UsdBudgetCaps:
    """The USD caps for a run/session (each ``None`` = that dimension is off)."""

    per_message_usd: Decimal | None = None
    per_session_usd: Decimal | None = None

    def any_set(self) -> bool:
        return self.per_message_usd is not None or self.per_session_usd is not None


@dataclass(frozen=True)
class BudgetPostureSnapshot:
    """Browser-safe budget diagnostics containing enums only, never values."""

    tracking: Literal["available", "unavailable", "unknown"] = "unknown"
    pricing: Literal["priced", "partially_unpriced", "unpriced", "unknown"] = "unknown"
    message_guard: Literal["enabled", "disabled", "unknown"] = "unknown"
    session_guard: Literal["within", "near", "exceeded", "disabled", "unknown"] = (
        "unknown"
    )
    monthly_guard: Literal["within", "near", "exceeded", "disabled", "unknown"] = (
        "unknown"
    )
    pre_turn_guard: Literal["enabled", "disabled", "unknown"] = "unknown"


def _cap_posture(spent: Decimal, cap: Decimal) -> Literal["within", "near", "exceeded"]:
    if spent > cap:
        return "exceeded"
    if spent >= cap * Decimal("0.8"):
        return "near"
    return "within"


@dataclass
class _MessageTotal:
    """What one message has cost with all the child runs that it started."""

    spent: Decimal = Decimal(0)


@dataclass
class _Account:
    """What one conversation has cost with all its child runs (ADR 0034 D1)."""

    session_spent: Decimal = Decimal(0)
    month: str = ""
    monthly_total: Decimal = Decimal(0)
    ledger_answers: int = 0
    seen_priced: bool = False
    seen_unpriced: bool = False
    monthly_accounting_incomplete: bool = False

    def take_monthly_total(self, month: str, total: Decimal, asked_after: int) -> None:
        """Keep an answer of the ledger. ``asked_after`` is ``ledger_answers`` when it
        was asked for: if another answer has arrived since then, from a run at work at
        the same time, this one can be the older of the two and must not lower the
        total. An answer that nothing overtook is always believed."""
        overtaken = self.ledger_answers != asked_after
        self.ledger_answers += 1
        if overtaken:
            if month < self.month:
                return
            if month == self.month:
                total = max(total, self.monthly_total)
        self.month, self.monthly_total = month, total


@dataclass
class BudgetChecker:
    """Per-session USD accumulator + cap test (ADR 0005).

    Built once per session-assembly and carried by the Agent Loop; the per-message total
    resets each run (:meth:`start_run`) while the per-session total persists across runs
    (and resets only when the session is rebuilt on resume). A child run gets a checker
    of its own that shares these totals (:meth:`for_child`); only the two flags behind
    the warnings of a run are its own.
    """

    caps: UsdBudgetCaps
    pricing: PricingTable
    model_id: str
    pre_turn_max_output_tokens: int | None = None
    # 063 (G22 Phase C; ADR 0010) — the OPTIONAL durable per-user-monthly dimension.
    # When ``ledger`` + ``principal_id`` + ``per_user_monthly_usd`` are ALL set,
    # ``record_turn`` (async) adds this turn's cost to the ``(principal_id, month)``
    # ledger and folds the returned monthly total into ``exceeded()``; ``month`` is a
    # caller-injectable ``YYYY-MM`` provider (default UTC now). All unset → no ledger
    # await → byte-identical to 055. ``loopplane.ledger`` is foundational (not tools).
    ledger: UsdLedger | None = None
    principal_id: str | None = None
    per_user_monthly_usd: Decimal | None = None
    month: Callable[[], str] = _utc_month_now
    _account: _Account = field(default_factory=_Account, init=False)
    _message: _MessageTotal = field(default_factory=_MessageTotal, init=False)
    _is_child: bool = field(default=False, init=False)
    _stopped: anyio.Event | None = field(default=None, init=False)
    _unpriced: bool = field(default=False, init=False)
    _ledger_unavailable: bool = field(default=False, init=False)

    def _monthly_active(self) -> bool:
        return (
            self.ledger is not None
            and self.principal_id is not None
            and self.per_user_monthly_usd is not None
        )

    def for_child(self) -> BudgetChecker:
        """A checker for child runs of the message that runs now (ADR 0034).

        It has the same caps and adds to the same totals. It stays with this message,
        also when the conversation has gone on to the next one (D2).
        """
        child = replace(self)
        child._account = self._account
        child._message = self._message
        child._is_child = True
        return child

    def start_run(self, stopped: anyio.Event | None = None) -> None:
        """Start a new per-message total; the per-session total persists. Child runs
        still at work keep the total they have, and a child run starts none.

        ``stopped`` is set when the run is stopped: a slow write to the ledger then
        holds it up only for a moment."""
        self._stopped = stopped
        if not self._is_child:
            self._message = _MessageTotal()

    def pre_turn_enabled(self) -> bool:
        """Whether enough local state exists to run a pre-turn estimate."""
        return self.pre_turn_max_output_tokens is not None and self.caps.any_set()

    def pre_turn_exceeded(self, estimated_input_tokens: int) -> bool:
        """Whether the next estimated turn would exceed a known in-memory cap.

        This is non-mutating and fail-open: without a configured max-output estimate,
        active per-message/per-session cap, or price for the model, it returns False.

        What the provider will cache is not known yet, so all the estimated input is
        counted at the higher of the input rate and the cache write rate (ADR 0033 D4).
        """
        if not self.pre_turn_enabled():
            return False
        # The same turn with none of the input and with all of it written to the cache.
        costs = [
            self.pricing.cost(
                TokenUsage(
                    input_tokens=estimated_input_tokens,
                    output_tokens=self.pre_turn_max_output_tokens,
                    cache_write_tokens=written,
                ),
                self.model_id,
            )
            for written in (0, estimated_input_tokens)
        ]
        cost = max((c for c in costs if c is not None), default=None)
        if cost is None:
            return False
        if (
            self.caps.per_message_usd is not None
            and self._message.spent + cost > self.caps.per_message_usd
        ):
            return True
        return (
            self.caps.per_session_usd is not None
            and self._account.session_spent + cost > self.caps.per_session_usd
        )

    async def used_up(self) -> bool:
        """Whether a cap was crossed before this run (#41). The message total is 0 at
        the start of a message, but not at the start of a child run (ADR 0034 D3).

        The monthly total is read afresh, for the current month: another session may
        have spent it, and a new month starts at zero. A ledger that raises or hangs
        refuses nobody and sets :attr:`ledger_unavailable`. A model without a price is
        not held to the monthly cap, as in :meth:`record_turn`.
        """
        self._ledger_unavailable = False
        if self._message_or_session_exceeded():
            return True
        if (
            self.ledger is None
            or self.principal_id is None
            or self.per_user_monthly_usd is None
            or self.model_id not in self.pricing.rates
        ):
            return False
        account = self._account
        try:
            month, asked_after = self.month(), account.ledger_answers
            with anyio.fail_after(_LEDGER_READ_SECONDS):
                # ``get`` is synchronous and may open a database connection.
                total = await to_thread.run_sync(
                    self.ledger.get, self.principal_id, month, abandon_on_cancel=True
                )
        except Exception:
            self._ledger_unavailable = True
            return False
        account.take_monthly_total(month, total, asked_after)
        return self._month_exceeded()

    async def record_turn(
        self, usage: TokenUsage, *, model_id: str | None = None
    ) -> Decimal | None:
        """Add this turn's USD cost to the per-message + per-session totals (and, when
        the monthly dimension is configured, to the durable per-user-monthly ledger).

        The cost is what :meth:`PricingTable.cost` says: ordinary input, cache reads,
        cache writes and output, each at its rate (053; ADR 0033). Returns the
        turn's cost, or ``None`` (fail-soft) when the model has no price — in which case
        nothing is accumulated. The monthly ledger ``add`` is **fail-open** (063; ADR
        0010 D9): one that raises or hangs sets :attr:`ledger_unavailable` and skips the
        monthly accumulation for that turn — never a crash, never a denial. With no
        monthly dimension this awaits nothing new (byte-identical to 055).

        ``model_id`` names another model than the session's own whose answer counts
        towards the same caps, such as the approval model (ADR 0032 D8).
        """
        account = self._account
        cost = self.pricing.cost(usage, self.model_id if model_id is None else model_id)
        if cost is None:
            self._unpriced = True
            account.seen_unpriced = True
            return None
        self._unpriced = False
        account.seen_priced = True
        self._message.spent += cost
        account.session_spent += cost
        if self._monthly_active():
            await self._add_to_month(cost)
        return cost

    async def _add_to_month(self, cost: Decimal) -> None:
        """Add ``cost`` to the durable ledger, once.

        FAIL-OPEN (ADR 0010 D9): a ledger that raises, or does not answer in time, must
        not crash, deny or hold up the run; the monthly cap is simply not enforced for
        this turn (the loop emits a public-safe diagnostic). A write that was given up
        may have landed or may land later, so it is never repeated: it could count
        twice. The account remembers that its month is no longer known to be complete,
        also when the run is cancelled from outside in the middle of the write.
        """
        assert self.ledger is not None and self.principal_id is not None
        account, stopped = self._account, self._stopped
        task = asyncio.current_task()
        assert task is not None
        cancelled_before = task.cancelling()
        recorded = False
        try:
            async with anyio.create_task_group() as group:
                limit = group.cancel_scope
                limit.deadline = anyio.current_time() + _LEDGER_WRITE_SECONDS
                if stopped is not None:
                    group.start_soon(_shorten, limit, stopped)
                with suppress(Exception):
                    month, asked_after = self.month(), account.ledger_answers
                    total = await self.ledger.add(self.principal_id, month, cost)
                    account.take_monthly_total(month, total, asked_after)
                    recorded = True
                limit.cancel()
        finally:
            self._ledger_unavailable = not recorded
            if not recorded:
                account.monthly_accounting_incomplete = True
        # A cancellation from outside that comes together with that of the scope is
        # taken for the scope's own, as in the gateway's ``_stop_on_cancel``.
        await anyio.lowlevel.checkpoint_if_cancelled()
        if task.cancelling() > cancelled_before:
            raise asyncio.CancelledError

    def guard_posture(self) -> BudgetPostureSnapshot:
        """Return fail-soft enum-only diagnostics without changing enforcement."""

        rate_available = self.model_id in self.pricing.rates
        has_priced = self._account.seen_priced or rate_available
        has_unpriced = self._account.seen_unpriced or not rate_available
        if has_priced and has_unpriced:
            pricing: Literal["priced", "partially_unpriced", "unpriced", "unknown"] = (
                "partially_unpriced"
            )
        elif has_priced:
            pricing = "priced"
        else:
            pricing = "unpriced"

        reliable_price = pricing == "priced"
        message_guard: Literal["enabled", "disabled", "unknown"]
        if self.caps.per_message_usd is None:
            message_guard = "disabled"
        else:
            message_guard = "enabled" if reliable_price else "unknown"

        session_guard: Literal["within", "near", "exceeded", "disabled", "unknown"]
        if self.caps.per_session_usd is None:
            session_guard = "disabled"
        elif reliable_price:
            session_guard = _cap_posture(
                self._account.session_spent, self.caps.per_session_usd
            )
        else:
            session_guard = "unknown"

        pre_turn_guard: Literal["enabled", "disabled", "unknown"]
        if not self.pre_turn_enabled():
            pre_turn_guard = "disabled"
        else:
            pre_turn_guard = "enabled" if reliable_price else "unknown"

        tracking: Literal["available", "unavailable", "unknown"] = "available"
        monthly_guard: Literal["within", "near", "exceeded", "disabled", "unknown"]
        if self.per_user_monthly_usd is None:
            monthly_guard = "disabled"
        elif not self._monthly_active() or not reliable_price:
            monthly_guard = "unknown"
        elif self._account.monthly_accounting_incomplete:
            tracking = "unavailable"
            monthly_guard = "unknown"
        else:
            assert self.ledger is not None and self.principal_id is not None
            try:
                monthly_total = self.ledger.get(self.principal_id, self.month())
            except Exception:
                tracking = "unavailable"
                monthly_guard = "unknown"
            else:
                monthly_guard = _cap_posture(monthly_total, self.per_user_monthly_usd)

        return BudgetPostureSnapshot(
            tracking=tracking,
            pricing=pricing,
            message_guard=message_guard,
            session_guard=session_guard,
            monthly_guard=monthly_guard,
            pre_turn_guard=pre_turn_guard,
        )

    def _message_or_session_exceeded(self) -> bool:
        return (
            self.caps.per_message_usd is not None
            and self._message.spent > self.caps.per_message_usd
        ) or (
            self.caps.per_session_usd is not None
            and self._account.session_spent > self.caps.per_session_usd
        )

    def _month_exceeded(self) -> bool:
        """Whether the total known for the current month is over the cap. A total kept
        from an earlier month, because the ledger has not answered since, says nothing
        about this one."""
        return (
            self.per_user_monthly_usd is not None
            and self._account.monthly_total > self.per_user_monthly_usd
            and self._account.month == self.month()
        )

    def exceeded(self) -> bool:
        """Whether a configured per-message, per-session, OR per-user-monthly USD cap is
        now crossed."""
        return self._message_or_session_exceeded() or self._month_exceeded()

    @property
    def spent(self) -> Decimal:
        """The USD of the current message, with the child runs that it started."""
        return self._message.spent

    @property
    def session_spent(self) -> Decimal:
        """The session's accumulated USD across runs, with their child runs (read-only;
        064 cost surfacing)."""
        return self._account.session_spent

    @property
    def unpriced(self) -> bool:
        """Whether the most recent turn recorded here had no price (fail-soft)."""
        return self._unpriced

    @property
    def ledger_unavailable(self) -> bool:
        """Whether the durable monthly ledger could not be reached the last time it was
        needed, before a run or after a turn (063; fail-open — the monthly cap was not
        enforced there)."""
        return self._ledger_unavailable
