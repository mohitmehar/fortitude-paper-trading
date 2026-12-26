"""Read-only adapters over ``candles``, ``funding_rates``, ``prices_latest`` and
``calendar_events``: Module 5's ``MarketData`` and ``CalendarSource`` ports.

Reads only. Nothing here writes market data, because nothing in the worker is
allowed to construct the venue adapter (import-linter, ``concrete-adapters-are-
private-to-the-seam``); the engine's ingest owns the writes.

All of it runs on the tables as they are in migration 0020. Two optional
extras are probed once and degrade to "no data" rather than failing:
``open_interest_samples`` (0025) and ``calendar_events.updated_at`` (0024).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.research.ports import (
    Bar,
    CalendarEvent,
    FundingPoint,
    OpenInterest,
)

_INSTRUMENT = (
    "(select id from instruments where symbol = :symbol order by (env = 'live') desc limit 1)"
)


async def _has_column(conn: AsyncConnection, table: str, column: str) -> bool:
    row = (
        await conn.execute(
            text(
                """
                select exists (select 1 from pg_attribute
                                where attrelid = to_regclass(:t) and attname = :c
                                  and attnum > 0 and not attisdropped)
                """
            ),
            {"t": f"public.{table}", "c": column},
        )
    ).scalar_one()
    return bool(row)


class PgMarketData:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def bars(self, symbol: str, resolution: str, start: datetime, end: datetime) -> list[Bar]:
        async with as_system(self._engine) as conn:
            rows = (
                await conn.execute(
                    text(
                        f"""
                        select c.ts, c.open, c.high, c.low, c.close
                          from candles c
                          join series s on s.id = c.series_id
                         where s.source = 'delta' and s.instrument_id = {_INSTRUMENT}
                           and c.resolution = :res and c.ts >= :start and c.ts < :end
                         order by c.ts
                        """  # noqa: S608 - _INSTRUMENT is a constant fragment
                    ),
                    {"symbol": symbol, "res": resolution, "start": start, "end": end},
                )
            ).all()
        return [Bar(r.ts, r.open, r.high, r.low, r.close) for r in rows]

    async def latest(self, symbol: str) -> tuple[Decimal, datetime] | None:
        async with as_system(self._engine) as conn:
            row = (
                await conn.execute(
                    text(
                        f"select mark, ts from prices_latest "  # noqa: S608
                        f"where instrument_id = {_INSTRUMENT} and mark is not null"
                    ),
                    {"symbol": symbol},
                )
            ).first()
        return None if row is None else (row.mark, row.ts)

    async def funding(self, symbol: str, since: datetime) -> list[FundingPoint]:
        async with as_system(self._engine) as conn:
            rows = (
                await conn.execute(
                    text(
                        f"select ts, rate, interval_hours from funding_rates "  # noqa: S608
                        f"where instrument_id = {_INSTRUMENT} and ts >= :since "
                        f"and not predicted order by ts"
                    ),
                    {"symbol": symbol, "since": since},
                )
            ).all()
        return [FundingPoint(r.ts, r.rate, r.interval_hours) for r in rows]

    async def open_interest(self, symbol: str, at: datetime) -> OpenInterest | None:
        async with as_system(self._engine) as conn:
            have = (
                await conn.execute(text("select to_regclass('public.open_interest_samples')"))
            ).scalar_one()
            if have is None:
                return None
            row = (
                await conn.execute(
                    text(
                        f"select ts, contracts, notional_paise from open_interest_samples "  # noqa: S608
                        f"where instrument_id = {_INSTRUMENT} and ts <= :at "
                        f"order by ts desc limit 1"
                    ),
                    {"symbol": symbol, "at": at},
                )
            ).first()
        return None if row is None else OpenInterest(row.contracts, int(row.notional_paise), row.ts)


class PgCalendarSource:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def events(
        self, start: datetime, end: datetime, instrument: str | None = None
    ) -> list[CalendarEvent]:
        async with as_system(self._engine) as conn:
            stamp = (
                "updated_at"
                if await _has_column(conn, "calendar_events", "updated_at")
                else "created_at"
            )
            rows = (
                await conn.execute(
                    text(
                        f"select id, ts, kind, instruments, title, source_url, {stamp} as stamp "  # noqa: S608
                        "from calendar_events where ts >= :start and ts < :end "
                        "and (cast(:inst as text) is null or :inst = any(instruments)) "
                        "order by ts"
                    ),
                    {"start": start, "end": end, "inst": instrument},
                )
            ).all()
        return [
            CalendarEvent(
                str(r.id), r.ts, r.kind, tuple(r.instruments), r.title, r.source_url, r.stamp
            )
            for r in rows
        ]
