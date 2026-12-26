"""A feed that is being refreshed is never seen empty.

The defect: ``DbFeed.refresh`` cleared its dictionaries and then awaited the
database one query at a time. A trader's session, and so its feed, is shared by
every request that trader makes, so a build that read the feed in that gap saw
no price and refused with "prices are paused" while the price was fresh. About
half of a burst of parallel card builds did.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fortitude_engine.trading.feed import DbFeed

NOW = datetime(2026, 11, 24, 9, 30, tzinfo=UTC)
D = Decimal


class SlowConn:
    """A connection whose every statement yields to the loop, as a real one does."""

    def __init__(self, instrument_id: Any) -> None:
        self.instrument_id = instrument_id
        self.statements = 0

    async def execute(self, statement: Any, params: Any = None) -> Any:
        await asyncio.sleep(0.005)  # a round trip
        self.statements += 1
        sql = str(statement)
        if "from prices_latest" in sql:
            return SimpleNamespace(first=lambda: SimpleNamespace(mark=D("2000.25"), ts=NOW))
        if "from orderbook_snapshots" in sql:
            row = SimpleNamespace(
                bids=[["2000.00", "5"]],
                asks=[["2000.50", "5"]],
                ts=NOW,
            )
            return SimpleNamespace(first=lambda: row)
        if "from funding_rates" in sql:
            rows = [
                SimpleNamespace(ts=NOW.replace(hour=8, minute=0), rate=D("0.0001")),
            ]
            return SimpleNamespace(first=lambda: rows[0], all=lambda: rows)
        if "from fx_rates" in sql:
            return SimpleNamespace(
                first=lambda: SimpleNamespace(rate=D(84), ts=NOW - timedelta(hours=1))
            )
        return []


async def test_a_reader_never_sees_the_feed_empty_while_it_refreshes() -> None:
    instrument = uuid4()
    conn = SlowConn(instrument)
    feed = DbFeed()
    await feed.refresh(conn, [(instrument, "X")], now=NOW, heartbeats=False)  # type: ignore[arg-type]
    assert feed.mark(instrument) is not None

    gaps: list[str] = []
    done = asyncio.Event()

    async def reader() -> None:
        while not done.is_set():
            if feed.mark(instrument) is None:
                gaps.append("mark")
            if feed.usd_inr() is None:
                gaps.append("fx")
            if feed.order_book(instrument) is None:
                gaps.append("book")
            await asyncio.sleep(0)

    async def refresher() -> None:
        for _ in range(10):
            await feed.refresh(conn, [(instrument, "X")], now=NOW, heartbeats=False)  # type: ignore[arg-type]
        done.set()

    await asyncio.gather(reader(), refresher())
    assert gaps == []


async def test_a_refresh_that_fails_leaves_the_last_good_feed_in_place() -> None:
    instrument = uuid4()
    conn = SlowConn(instrument)
    feed = DbFeed()
    await feed.refresh(conn, [(instrument, "X")], now=NOW, heartbeats=False)  # type: ignore[arg-type]

    class Broken(SlowConn):
        async def execute(self, statement: Any, params: Any = None) -> Any:
            if self.statements > 2:
                raise ConnectionError("the database went away")
            return await super().execute(statement, params)

    with contextlib.suppress(ConnectionError):
        await feed.refresh(Broken(instrument), [(instrument, "X")], now=NOW, heartbeats=False)  # type: ignore[arg-type]
    assert feed.mark(instrument) is not None and feed.usd_inr() == D(84)


async def test_a_funding_boundary_reads_its_own_windows_rate() -> None:
    """Review R6b: the charge at 16:00 is the 08:00 window's, not the 16:00 prediction."""
    instrument = uuid4()

    class Windows(SlowConn):
        async def execute(self, statement: Any, params: Any = None) -> Any:
            if "from funding_rates" in str(statement):
                rows = [
                    SimpleNamespace(ts=NOW.replace(hour=16, minute=0), rate=D("0.0009")),
                    SimpleNamespace(ts=NOW.replace(hour=8, minute=0), rate=D("0.0001")),
                ]
                return SimpleNamespace(first=lambda: rows[0], all=lambda: rows)
            return await super().execute(statement, params)

    feed = DbFeed()
    later = NOW.replace(hour=16, minute=30)
    await feed.refresh(Windows(instrument), [(instrument, "X")], now=later, heartbeats=False)  # type: ignore[arg-type]
    assert feed.funding_rate(instrument) == D("0.0009")  # the newest row, as before
    assert feed.funding_rate_for(instrument, NOW.replace(hour=16, minute=0)) == D("0.0001")
    assert feed.funding_rate_for(instrument, NOW.replace(hour=0, minute=0)) == D("0.0009")
