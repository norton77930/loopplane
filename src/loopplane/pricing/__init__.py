"""Server-side pricing (spec 053; gap G21, Phase A): pure token-usage → USD cost.

A host-supplied :class:`PricingTable` maps a model id to its per-token USD rates; its
:meth:`PricingTable.cost` returns the **exact** :class:`decimal.Decimal` USD cost of a
:class:`loopplane.model.TokenUsage` record, or ``None`` for a model it has no price for.

**Pure metadata**: pricing enforces nothing, makes no network call, and ships no prices
— the loop and gateway never import it. A host or observability layer calls
:meth:`PricingTable.cost` on demand, and (since spec 055) ``loopplane.budget`` reuses
it to enforce USD caps; pricing itself stays byte-identical and unenforcing. USD budget
caps / enforcement (G22 Phase B) build on it in :mod:`loopplane.budget` (spec 055; ADR
0005), default-off so the runtime is byte-identical when no caps are configured.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from loopplane.model.boundary import TokenUsage

__all__ = ["PricingRate", "PricingTable"]


@dataclass(frozen=True)
class PricingRate:
    """A model's per-token USD rates (exact decimals).

    ``cache_read_rate`` and ``cache_write_rate`` price the input tokens read from and
    written to the provider's prompt cache (ADR 0033). ``None`` means the input rate.
    They are keyword-only, so that they cannot be given in the wrong order.
    """

    input_rate: Decimal
    output_rate: Decimal
    cache_read_rate: Decimal | None = field(default=None, kw_only=True)
    cache_write_rate: Decimal | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class PricingTable:
    """A host-supplied, immutable mapping of model id → :class:`PricingRate` (spec 053).

    The runtime ships no prices: the host constructs the table from its own rate data.
    """

    rates: Mapping[str, PricingRate]

    def cost(self, usage: TokenUsage, model: str) -> Decimal | None:
        """The exact USD cost of ``usage`` under ``model``'s rate, or ``None`` when the
        model has no price (never a guessed value, never a crash).

        ``input_tokens`` includes the cached and written tokens, so the ordinary input
        is what is left, never below 0 (ADR 0033 D3). Exactly::

            ordinary = input_tokens - cached_tokens - cache_write_tokens
            cost = ordinary × input_rate
                 + cached_tokens × cache_read_rate
                 + cache_write_tokens × cache_write_rate
                 + output_tokens × output_rate

        A cache rate that is not given is the input rate; no discount is guessed.
        """

        rate = self.rates.get(model)
        if rate is None:
            return None
        read_rate = rate.cache_read_rate
        if read_rate is None:
            read_rate = rate.input_rate
        write_rate = rate.cache_write_rate
        if write_rate is None:
            write_rate = rate.input_rate
        ordinary = max(
            usage.input_tokens - usage.cached_tokens - usage.cache_write_tokens, 0
        )
        return (
            ordinary * rate.input_rate
            + usage.cached_tokens * read_rate
            + usage.cache_write_tokens * write_rate
            + usage.output_tokens * rate.output_rate
        )
