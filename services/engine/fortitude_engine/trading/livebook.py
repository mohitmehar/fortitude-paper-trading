"""The live order book, read through the market-data seam.

CLAUDE.md says the paper venue "fills on the live order book". The book the
venue used to read was the newest row of ``orderbook_snapshots``, which ingest
writes every 30 seconds for the replay harness (D7), while the venue refuses an
entry on a book older than 10 seconds. Both rules are right; together they
refused about two entries in three.

So a fill is priced on a book read *now*, through
:meth:`fortitude_core.venues.VenueMarketData.order_book` (public, no
credential, no method that could place anything). The paper venue keeps its
synchronous feed: the service reads the live book first and puts it in front of
the venue (``DbFeed.adopt_live_book``), exactly as it already does for the
stored rows.

**Fails closed.** The book keeps the venue's own timestamp, so a book the venue
has stopped updating is old and the venue's 10 s rule refuses an entry on it.
When the read itself fails the service leaves the stored snapshot in place, and
that is almost always older than 10 s, so the entry is refused. Exits never
look at the age (R13), so a close or a stop is unaffected either way.
"""

from __future__ import annotations

import asyncio
import contextlib
from contextlib import AsyncExitStack
from decimal import Decimal
from typing import Protocol

import structlog

from fortitude_core.config import Settings
from fortitude_core.venues.base import OrderBook, VenueMarketData
from fortitude_core.venues.factory import open_market_data
from fortitude_engine.paper.book import BookLevel, OrderBookSnapshot

__all__ = ["LazyMarketDataBooks", "LiveBookSource", "snapshot_from_venue"]

log = structlog.get_logger(__name__)


class LiveBookSource(Protocol):
    """The one thing the trade service needs of the market-data seam."""

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook: ...


def snapshot_from_venue(book: OrderBook) -> OrderBookSnapshot | None:
    """The venue's book as the paper venue reads it, or ``None`` if unusable.

    Sizes are whole contracts; a level showing less than one contract is not
    fillable and is dropped. A crossed or unordered book is no book (the same
    rule ``DbFeed`` applies to a stored row), and so is a side with no depth.
    """

    def levels(raw: object) -> tuple[BookLevel, ...]:
        out: list[BookLevel] = []
        for level in raw:  # type: ignore[attr-defined]
            size = int(Decimal(level.size))
            if size > 0:
                out.append(BookLevel(Decimal(level.price), size))
        return tuple(out)

    try:
        bids, asks = levels(book.bids), levels(book.asks)
        if not bids or not asks:
            return None
        return OrderBookSnapshot(bids, asks, book.ts)
    except (ValueError, TypeError, ArithmeticError):
        return None


class LazyMarketDataBooks:
    """A :class:`LiveBookSource` that opens the configured feed on first use.

    The api builds its context before an event loop is running, and the feed
    owns a connection pool that must be closed, so it is opened here on the
    first read and released by :meth:`aclose` at shutdown.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._stack: AsyncExitStack | None = None
        self._feed: VenueMarketData | None = None
        self._lock = asyncio.Lock()

    async def _open(self) -> VenueMarketData:
        async with self._lock:
            if self._feed is None:
                stack = AsyncExitStack()
                self._feed = await stack.enter_async_context(open_market_data(self._settings))
                self._stack = stack
            return self._feed

    async def order_book(self, symbol: str, *, levels: int) -> OrderBook:
        feed = await self._open()
        return await feed.order_book(symbol, levels=levels)

    async def aclose(self) -> None:
        async with self._lock:
            stack, self._stack, self._feed = self._stack, None, None
        if stack is not None:
            with contextlib.suppress(Exception):
                await stack.aclose()
