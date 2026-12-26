"""Read ports: what Module 5 needs from our own tables, nothing more.

Everything here is read-only. The Postgres adapters (candles, funding_rates,
prices_latest, calendar_events, instruments) belong with whoever wires the
worker; the in-memory ones in ``testing.py`` define the contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Bar:
    ts: datetime  # bar open, UTC
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True, slots=True)
class FundingPoint:
    ts: datetime
    rate: Decimal  # decimal fraction of notional per interval; positive = longs paid
    interval_hours: int = 8


@dataclass(frozen=True, slots=True)
class OpenInterest:
    contracts: Decimal
    notional_paise: int  # at the mark, converted by the adapter
    at: datetime


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    id: str
    ts: datetime
    kind: str
    instruments: tuple[str, ...]
    title: str
    source_url: str | None
    updated_at: datetime


class MarketData(Protocol):
    async def bars(self, symbol: str, resolution: str, start: datetime, end: datetime) -> list[Bar]:
        """Ascending by ts, ``start <= ts < end``."""
        ...

    async def latest(self, symbol: str) -> tuple[Decimal, datetime] | None:
        """Mark price and the time it was taken."""
        ...

    async def funding(self, symbol: str, since: datetime) -> list[FundingPoint]: ...

    async def open_interest(self, symbol: str, at: datetime) -> OpenInterest | None: ...


class CalendarSource(Protocol):
    async def events(
        self, start: datetime, end: datetime, instrument: str | None = None
    ) -> list[CalendarEvent]: ...
