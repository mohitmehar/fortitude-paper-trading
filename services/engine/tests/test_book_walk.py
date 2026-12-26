"""The book walk, and the oracle that checks it.

The oracle is written here, separately from the venue, on purpose (spec: Paper
venue 4, "two oracles"). If both were the same code the test would only prove
the code agrees with itself.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_engine.paper.book import OrderBookSnapshot, walk
from fortitude_engine.testing import book

D = Decimal


def oracle_walk(levels: list[tuple[str, int]], size: int) -> list[tuple[Decimal, int]]:
    """An independent minimal book walk: take each level at its own price."""
    out: list[tuple[Decimal, int]] = []
    left = size
    for price, available in levels:
        if left <= 0:
            break
        take = min(left, available)
        out.append((Decimal(price), take))
        left -= take
    return out


def test_a_buy_takes_asks_level_by_level_at_each_price() -> None:
    snapshot = book(bids=[("99", 10)], asks=[("100", 3), ("101", 5), ("102", 20)])
    fills = walk(snapshot, side="long", size=6)
    assert [(f.price, f.size) for f in fills] == [(D(100), 3), (D(101), 3)]


def test_a_sell_takes_bids() -> None:
    snapshot = book(bids=[("99", 2), ("98", 4)], asks=[("100", 10)])
    fills = walk(snapshot, side="short", size=5)
    assert [(f.price, f.size) for f in fills] == [(D(99), 2), (D(98), 3)]


def test_the_walk_equals_the_independent_oracle() -> None:
    asks = [("100", 3), ("101", 5), ("102", 20)]
    snapshot = book(bids=[("99", 10)], asks=asks)
    for size in range(1, 30):
        fills = walk(snapshot, side="long", size=size)
        assert [(f.price, f.size) for f in fills] == oracle_walk(asks, size)


def test_depth_exhausted_fills_what_there_is_and_no_more() -> None:
    snapshot = book(bids=[("99", 1)], asks=[("100", 2)])
    fills = walk(snapshot, side="long", size=10)
    assert sum(f.size for f in fills) == 2


def test_an_empty_side_fills_nothing() -> None:
    snapshot = book(bids=[("99", 1)], asks=[])
    assert walk(snapshot, side="long", size=5) == []


def test_no_fill_price_is_outside_the_walk_range() -> None:
    snapshot = book(bids=[("99", 10)], asks=[("100", 3), ("101", 5)])
    fills = walk(snapshot, side="long", size=8)
    assert all(D(100) <= f.price <= D(101) for f in fills)


def test_average_price_is_the_size_weighted_mean() -> None:
    snapshot = book(bids=[("99", 10)], asks=[("100", 1), ("102", 1)])
    fills = walk(snapshot, side="long", size=2)
    assert OrderBookSnapshot.average(fills) == D(101)


def test_average_of_nothing_is_none() -> None:
    assert OrderBookSnapshot.average([]) is None


def test_a_limit_clips_the_walk_at_its_price() -> None:
    snapshot = book(bids=[("99", 10)], asks=[("100", 3), ("101", 5)])
    fills = walk(snapshot, side="long", size=8, limit=D(100))
    assert [(f.price, f.size) for f in fills] == [(D(100), 3)]


def test_a_sell_limit_clips_below_its_price() -> None:
    snapshot = book(bids=[("99", 3), ("98", 5)], asks=[("100", 10)])
    fills = walk(snapshot, side="short", size=8, limit=D(99))
    assert [(f.price, f.size) for f in fills] == [(D(99), 3)]


def test_best_prices_and_the_spread() -> None:
    snapshot = book(bids=[("99", 10)], asks=[("100", 3)])
    assert snapshot.best_bid == D(99)
    assert snapshot.best_ask == D(100)
    assert snapshot.is_empty("long") is False
    empty = book(bids=[], asks=[])
    assert empty.best_bid is None
    assert empty.best_ask is None
    assert empty.is_empty("long") is True
    assert empty.is_empty("short") is True


def test_age_in_seconds_uses_the_snapshot_time() -> None:
    snapshot = book(bids=[("99", 1)], asks=[("100", 1)])
    assert snapshot.age_seconds(snapshot.at) == 0
    later = snapshot.at.replace(second=snapshot.at.second + 11)
    assert snapshot.age_seconds(later) == 11


def test_walk_refuses_a_negative_size() -> None:
    snapshot = book(bids=[("99", 1)], asks=[("100", 1)])
    with pytest.raises(ValueError, match="size"):
        walk(snapshot, side="long", size=-1)


def test_a_crossed_book_is_rejected_when_built() -> None:
    with pytest.raises(ValueError, match="crossed"):
        book(bids=[("101", 1)], asks=[("100", 1)])
