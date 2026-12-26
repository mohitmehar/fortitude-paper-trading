"""The recorded order book, and the walk that fills against it.

The paper venue never prices a fill at the mid. A buy takes asks and a sell
takes bids, level by level, at each level's own price, and stops when the depth
runs out — which is how a thin stock-perp book produces an average price well
above the best ask, and why the trader is shown "filled at 3 prices".

Queue position is not modelled (spec, Discuss 1: Claude's default). A resting
order fills only when the opposite best price crosses it, which is pessimistic
and flatters nobody.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal

from fortitude_core.money import MONEY_CONTEXT

__all__ = ["BookFill", "BookLevel", "OrderBookSnapshot", "walk"]

Side = Literal["long", "short"]

_ZERO: Final = Decimal(0)


@dataclass(frozen=True, slots=True)
class BookLevel:
    """One price level: a price and the contracts shown at it."""

    price: Decimal
    size: int

    def __post_init__(self) -> None:
        if not isinstance(self.price, Decimal):
            raise TypeError("a book price must be a Decimal; floats lose paise")
        if self.size <= 0:
            raise ValueError(f"a book level shows at least one contract, got {self.size}")


@dataclass(frozen=True, slots=True)
class BookFill:
    """What one level gave: its own price, never the mid and never an average."""

    price: Decimal
    size: int


@dataclass(frozen=True, slots=True)
class OrderBookSnapshot:
    """One recorded L2 book. Best price first on each side."""

    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]
    at: datetime

    def __post_init__(self) -> None:
        for name, levels, descending in (("bids", self.bids, True), ("asks", self.asks, False)):
            prices = [level.price for level in levels]
            ordered = sorted(prices, reverse=descending)
            if prices != ordered:
                raise ValueError(f"{name} must be best price first, got {prices}")
        if self.bids and self.asks and self.bids[0].price >= self.asks[0].price:
            raise ValueError(
                f"crossed book: best bid {self.bids[0].price} is not below "
                f"best ask {self.asks[0].price}"
            )

    @property
    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None

    def levels(self, side: Side) -> Sequence[BookLevel]:
        """The side a `side` order takes: a buy takes asks, a sell takes bids."""
        return self.asks if side == "long" else self.bids

    def is_empty(self, side: Side) -> bool:
        return not self.levels(side)

    def age_seconds(self, now: datetime) -> int:
        """Whole seconds since the snapshot. Negative ages clamp to zero."""
        delta = (now - self.at).total_seconds()
        return max(0, int(delta))

    @staticmethod
    def average(fills: Iterable[BookFill]) -> Decimal | None:
        """The size-weighted mean of a walk, or ``None`` if nothing filled."""
        total_size = 0
        total_value = _ZERO
        for fill in fills:
            total_size += fill.size
            total_value += MONEY_CONTEXT.multiply(fill.price, Decimal(fill.size))
        if total_size == 0:
            return None
        return MONEY_CONTEXT.divide(total_value, Decimal(total_size))


def walk(
    snapshot: OrderBookSnapshot,
    *,
    side: Side,
    size: int,
    limit: Decimal | None = None,
) -> list[BookFill]:
    """Take ``size`` contracts off the book, level by level, at each level's price.

    ``limit`` clips the walk: a buy will not pay above it and a sell will not
    sell below it, which is how a marketable limit order fills its crossing part
    and rests the remainder.

    Returns what the depth could give, which may be less than ``size`` or
    nothing at all. The caller decides whether the remainder rests or is
    cancelled ``DEPTH_EXHAUSTED``.
    """
    if size < 0:
        raise ValueError(f"size cannot be negative, got {size}")
    if limit is not None and not isinstance(limit, Decimal):
        raise TypeError("a limit price must be a Decimal; floats lose paise")

    fills: list[BookFill] = []
    remaining = size
    for level in snapshot.levels(side):
        if remaining <= 0:
            break
        if limit is not None:
            if side == "long" and level.price > limit:
                break
            if side == "short" and level.price < limit:
                break
        take = min(remaining, level.size)
        fills.append(BookFill(price=level.price, size=take))
        remaining -= take
    return fills
