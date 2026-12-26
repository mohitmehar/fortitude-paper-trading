"""A synchronous view of what market-data ingest has already stored.

``EngineFeed`` is deliberately synchronous (the paper venue prices a fill from a
book that is already in memory), so the database is read once, up front, by
:meth:`DbFeed.refresh`, and the venue then reads dictionaries. Nothing here
reaches a venue or the network: the only inputs are ``prices_latest``,
``orderbook_snapshots``, ``funding_rates`` and ``fx_rates``, written by the
market-data jobs.

Anything missing or too old is simply absent (``None``), and the paper venue and
the risk engine both refuse on an absent price. Absent never means a default.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_engine.paper.book import BookLevel, OrderBookSnapshot
from fortitude_engine.paper.funding import rate_for_boundary

__all__ = ["FX_MAX_AGE", "DbFeed"]

FX_MAX_AGE: Final = timedelta(hours=48)
"""Spec 01 (Assumption, FX_RATE_MAX_AGE_HOURS): an older rate blocks sizing."""

FUNDING_HISTORY: Final = timedelta(hours=72)
"""Assumption (review R6b): how many hours of funding windows each refresh keeps,
so a boundary is charged at its own window's rate. 72 h is the funding
backfill window, and covers a weekend of catch-up after downtime."""


def _levels(raw: Any) -> tuple[BookLevel, ...] | None:
    try:
        return tuple(BookLevel(Decimal(str(p)), int(Decimal(str(s)))) for p, s in raw)
    except (InvalidOperation, ValueError, TypeError):
        return None


class DbFeed:
    """``EngineFeed`` over rows read by :meth:`refresh`."""

    def __init__(self) -> None:
        self._books: dict[UUID, OrderBookSnapshot] = {}
        self._marks: dict[UUID, tuple[Decimal, datetime]] = {}
        self._funding: dict[UUID, Decimal] = {}
        self._funding_windows: dict[UUID, list[tuple[datetime, Decimal]]] = {}
        self._fx: Decimal | None = None
        self.heartbeats: dict[str, str] = {}

    async def refresh(
        self,
        conn: AsyncConnection,
        instruments: Iterable[tuple[UUID, str]],
        *,
        now: datetime,
        heartbeats: bool = True,
    ) -> None:
        # Built aside and swapped in at the end. This used to clear the live
        # dictionaries and then await the database one query at a time, so any
        # other task holding this feed (a trader's session is shared by every
        # request) read an empty feed in between and refused with "prices are
        # paused" although the price was fresh.
        books: dict[UUID, OrderBookSnapshot] = {}
        marks: dict[UUID, tuple[Decimal, datetime]] = {}
        funding: dict[UUID, Decimal] = {}
        windows: dict[UUID, list[tuple[datetime, Decimal]]] = {}
        fx_rate: Decimal | None = None
        for instrument_id, _symbol in instruments:
            price = (
                await conn.execute(
                    text("select mark, ts from prices_latest where instrument_id = :i"),
                    {"i": instrument_id},
                )
            ).first()
            if price is not None and price.mark is not None:
                marks[instrument_id] = (price.mark, price.ts)

            book = (
                await conn.execute(
                    text(
                        "select bids, asks, ts from orderbook_snapshots "
                        "where instrument_id = :i order by ts desc limit 1"
                    ),
                    {"i": instrument_id},
                )
            ).first()
            if book is not None:
                bids, asks = _levels(book.bids), _levels(book.asks)
                if bids is not None and asks is not None:
                    # A crossed or unordered book is no book.
                    with contextlib.suppress(ValueError):
                        books[instrument_id] = OrderBookSnapshot(bids, asks, book.ts)

            rows = (
                await conn.execute(
                    text(
                        "select ts, rate from funding_rates where instrument_id = :i "
                        "and ts >= :since order by ts desc"
                    ),
                    {"i": instrument_id, "since": now - FUNDING_HISTORY},
                )
            ).all()
            if rows:
                funding[instrument_id] = rows[0].rate
                windows[instrument_id] = [(r.ts, r.rate) for r in rows]
            else:
                rate = (
                    await conn.execute(
                        text(
                            "select rate from funding_rates where instrument_id = :i "
                            "order by ts desc limit 1"
                        ),
                        {"i": instrument_id},
                    )
                ).first()
                if rate is not None:
                    funding[instrument_id] = rate.rate

        fx = (
            await conn.execute(
                text("select rate, ts from fx_rates where pair = 'USDINR' order by ts desc limit 1")
            )
        ).first()
        if fx is not None and now - fx.ts <= FX_MAX_AGE:
            fx_rate = fx.rate

        self._books, self._marks, self._funding, self._fx = books, marks, funding, fx_rate
        self._funding_windows = windows

        if not heartbeats:
            return  # the app role has no grant on service_heartbeats
        beats = await conn.execute(
            text(
                "select service, detail->>'state' as state from service_heartbeats "
                "where service like 'feed:%'"
            )
        )
        self.heartbeats = {
            str(r.service).removeprefix("feed:"): str(r.state) for r in beats if r.state is not None
        }

    def adopt_live_book(self, instrument_id: UUID, book: OrderBookSnapshot) -> None:
        """Replace the stored snapshot with a book the venue was just asked for.

        A single assignment, so a reader sees the old book or the new one and
        never a gap. The next :meth:`refresh` puts the stored row back; callers
        that need the live book read it again after refreshing.
        """
        self._books[instrument_id] = book

    # -- EngineFeed -------------------------------------------------------
    def order_book(self, instrument_id: UUID) -> OrderBookSnapshot | None:
        return self._books.get(instrument_id)

    def mark(self, instrument_id: UUID) -> tuple[Decimal, datetime] | None:
        return self._marks.get(instrument_id)

    def funding_rate(self, instrument_id: UUID) -> Decimal | None:
        return self._funding.get(instrument_id)

    def funding_rate_for(self, instrument_id: UUID, boundary: datetime) -> Decimal | None:
        """The rate of the window ending at ``boundary`` (review R6b)."""
        return rate_for_boundary(
            self._funding_windows.get(instrument_id, ()),
            boundary,
            latest=self._funding.get(instrument_id),
        )

    def usd_inr(self) -> Decimal | None:
        return self._fx

    # -- feed state, for the risk context ---------------------------------
    def feed_state(self, symbol: str) -> str:
        """``live`` only when ingest last recorded a tradeable state, else ``unknown``.

        No heartbeat at all is unknown (rule 11): a feed nobody has ever
        reported on is not a feed we can trade on.
        """
        return "live" if self.heartbeats.get(symbol) in ("fresh", "stale") else "unknown"
