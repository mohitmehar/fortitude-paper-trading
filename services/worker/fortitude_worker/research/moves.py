"""Price moves from our own candles. Decimal only; a percentage is rounded once, here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from fortitude_worker.research.ports import Bar, MarketData

TEN_THOUSAND_RUPEES_PAISE: Final = 1_000_000
_HUNDRED: Final = Decimal(100)


def pct_change(before: Decimal, after: Decimal) -> Decimal:
    """(after - before) / before, in percent, to 2 decimals (half up)."""
    if before <= 0:
        raise ValueError("a percentage move needs a positive starting price")
    return ((after - before) / before * _HUNDRED).quantize(Decimal("0.01"), ROUND_HALF_UP)


def paise_on_ten_thousand(pct: Decimal) -> int:
    """'about Rs X on Rs 10,000', in integer paise (rounded half up on the paise)."""
    return int((pct / _HUNDRED * TEN_THOUSAND_RUPEES_PAISE).quantize(Decimal(1), ROUND_HALF_UP))


def floor_minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


@dataclass(frozen=True, slots=True)
class Move:
    start_price: Decimal
    end_price: Decimal
    start: datetime
    end: datetime
    pct: Decimal


async def move_between(md: MarketData, symbol: str, start: datetime, end: datetime) -> Move | None:
    """From the close of the start minute to the close of the end minute."""
    s, e = floor_minute(start), floor_minute(end)
    bars = await md.bars(symbol, "1m", s, e + timedelta(minutes=1))
    by_ts = {b.ts: b for b in bars}
    first, last = by_ts.get(s), by_ts.get(e)
    if first is None or last is None:
        return None
    return Move(first.close, last.close, s, e, pct_change(first.close, last.close))


async def move_since(
    md: MarketData, symbol: str, published: datetime, now: datetime
) -> tuple[Move, int] | None:
    """The move from the headline's publish minute to the latest price.

    (Assumption) 'price at the publish minute' is that minute's 1m close. Returns the
    move and the latest price's age in seconds, so a stale price can say so.
    """
    first = await md.bars(
        symbol, "1m", floor_minute(published), floor_minute(published) + timedelta(minutes=1)
    )
    latest = await md.latest(symbol)
    if not first or latest is None:
        return None
    price, ts = latest
    pct = pct_change(first[0].close, price)
    return Move(first[0].close, price, floor_minute(published), ts, pct), int(
        (now - ts).total_seconds()
    )


def largest_bar_move(bars: list[Bar]) -> Decimal:
    return max((abs(pct_change(b.open, b.close)) for b in bars), default=Decimal(0))
