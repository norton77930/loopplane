"""USD budget enforcement (spec 055; gap G22 Phase B; ADR 0005).

Builds on 053's pure pricing (``loopplane.pricing``) to enforce per-message /
per-session USD caps INSIDE the Agent Loop turn cycle — the only place ``TokenUsage``
exists (on ``TurnEnd``). A :class:`BudgetChecker` accumulates a run's USD cost from each
turn's usage and reports when a cap is crossed; the loop then terminates with the
``budget-exceeded`` reason after the crossing turn (USD is knowable only post-turn, so
spend is bounded to ≈ cap + one turn). A later run whose per-session or monthly cap is
already crossed is refused before its first model call (:meth:`BudgetChecker.used_up`).

**Default-off**: with no caps configured no ``BudgetChecker`` is built, the loop's
optional collaborator stays ``None``, and the runtime is byte-identical. **Fail-soft**:
an unpriced model (``PricingTable.cost`` → ``None``) is NOT enforced for that turn (a
diagnostic is emitted), never a crash or a guessed price. Exact
:class:`decimal.Decimal` money. The durable per-user-monthly ledger (Phase C) is
deferred (ADR 0005 D7).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

import anyio
from anyio import to_thread

from loopplane.ledger import UsdLedger
from loopplane.model.boundary import TokenUsage
from loopplane.pricing import PricingTable

__all__ = ["BudgetPostureSnapshot", "UsdBudgetCaps", "BudgetChecker"]


# How long a run waits for the ledger before its first turn. A ledger that hangs must
# not hold the answer back: the run goes on as with one that raises (ADR 0010 D9).
_LEDGER_READ_SECONDS = 5.0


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
class BudgetChecker:
    """Per-session USD accumulator + cap test (ADR 0005).

    Built once per session-assembly and carried by the Agent Loop; the per-message total
    resets each run (:meth:`start_run`) while the per-session total persists across runs
    (and resets only when the session is rebuilt on resume).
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
    _message_spent: Decimal = field(default=Decimal(0), init=False)
    _session_spent: Decimal = field(default=Decimal(0), init=False)
    _monthly_total: Decimal = field(default=Decimal(0), init=False)
    _unpriced: bool = field(default=False, init=False)
    _ledger_unavailable: bool = field(default=False, init=False)
    _seen_priced: bool = field(default=False, init=False)
    _seen_unpriced: bool = field(default=False, init=False)
    _monthly_accounting_incomplete: bool = field(default=False, init=False)

    def _monthly_active(self) -> bool:
        return (
            self.ledger is not None
            and self.principal_id is not None
            and self.per_user_monthly_usd is not None
        )

    def start_run(self) -> None:
        """Reset the per-message accumulator; the per-session total persists."""
        self._message_spent = Decimal(0)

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
            and self._message_spent + cost > self.caps.per_message_usd
        ):
            return True
        return (
            self.caps.per_session_usd is not None
            and self._session_spent + cost > self.caps.per_session_usd
        )

    async def used_up(self) -> bool:
        """Whether a cap that outlives a message was crossed before this run (#41).

        The monthly total is read afresh, for the current month: another session may
        have spent it, and a new month starts at zero. A ledger that raises or hangs
        refuses nobody and sets :attr:`ledger_unavailable`. A model without a price is
        not held to the monthly cap, as in :meth:`record_turn`.
        """
        self._ledger_unavailable = False
        if (
            self.caps.per_session_usd is not None
            and self._session_spent > self.caps.per_session_usd
        ):
            return True
        if (
            self.ledger is None
            or self.principal_id is None
            or self.per_user_monthly_usd is None
            or self.model_id not in self.pricing.rates
        ):
            return False
        try:
            with anyio.fail_after(_LEDGER_READ_SECONDS):
                # ``get`` is synchronous and may open a database connection.
                self._monthly_total = await to_thread.run_sync(
                    self.ledger.get,
                    self.principal_id,
                    self.month(),
                    abandon_on_cancel=True,
                )
        except Exception:
            self._ledger_unavailable = True
            return False
        return self._monthly_total > self.per_user_monthly_usd

    async def record_turn(
        self, usage: TokenUsage, *, model_id: str | None = None
    ) -> Decimal | None:
        """Add this turn's USD cost to the per-message + per-session totals (and, when
        the monthly dimension is configured, to the durable per-user-monthly ledger).

        The cost is what :meth:`PricingTable.cost` says: ordinary input, cache reads,
        cache writes and output, each at its rate (053; ADR 0033). Returns the
        turn's cost, or ``None`` (fail-soft) when the model has no price — in which case
        nothing is accumulated. The monthly ledger ``add`` is **fail-open** (063; ADR
        0010 D9): a ledger outage sets :attr:`ledger_unavailable` and skips the monthly
        accumulation for that turn — never a crash, never a denial. With no monthly
        dimension this awaits nothing new (byte-identical to 055).

        ``model_id`` names another model than the session's own whose answer counts
        towards the same caps, such as the approval model (ADR 0032 D8).
        """
        cost = self.pricing.cost(usage, self.model_id if model_id is None else model_id)
        if cost is None:
            self._unpriced = True
            self._seen_unpriced = True
            return None
        self._unpriced = False
        self._seen_priced = True
        self._message_spent += cost
        self._session_spent += cost
        if self._monthly_active():
            assert self.ledger is not None and self.principal_id is not None
            try:
                self._monthly_total = await self.ledger.add(
                    self.principal_id, self.month(), cost
                )
                self._ledger_unavailable = False
            except Exception:
                # FAIL-OPEN: a ledger outage must not crash or deny the run; the monthly
                # cap is simply not enforced for this turn (a public-safe diagnostic is
                # emitted by the loop). The projection remembers that accounting is no
                # longer complete for this in-memory checker lifetime.
                self._ledger_unavailable = True
                self._monthly_accounting_incomplete = True
        return cost

    def guard_posture(self) -> BudgetPostureSnapshot:
        """Return fail-soft enum-only diagnostics without changing enforcement."""

        rate_available = self.model_id in self.pricing.rates
        has_priced = self._seen_priced or rate_available
        has_unpriced = self._seen_unpriced or not rate_available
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
            session_guard = _cap_posture(self._session_spent, self.caps.per_session_usd)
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
        elif self._monthly_accounting_incomplete:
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

    def exceeded(self) -> bool:
        """Whether a configured per-message, per-session, OR per-user-monthly USD cap is
        now crossed."""
        if (
            self.caps.per_message_usd is not None
            and self._message_spent > self.caps.per_message_usd
        ):
            return True
        if (
            self.caps.per_session_usd is not None
            and self._session_spent > self.caps.per_session_usd
        ):
            return True
        return (
            self.per_user_monthly_usd is not None
            and self._monthly_total > self.per_user_monthly_usd
        )

    @property
    def spent(self) -> Decimal:
        """The current run's accumulated USD."""
        return self._message_spent

    @property
    def session_spent(self) -> Decimal:
        """The session's accumulated USD across runs (read-only; 064 cost surfacing)."""
        return self._session_spent

    @property
    def unpriced(self) -> bool:
        """Whether the most recent recorded turn had no price (fail-soft)."""
        return self._unpriced

    @property
    def ledger_unavailable(self) -> bool:
        """Whether the durable monthly ledger could not be reached the last time it was
        needed, before a run or after a turn (063; fail-open — the monthly cap was not
        enforced there)."""
        return self._ledger_unavailable
