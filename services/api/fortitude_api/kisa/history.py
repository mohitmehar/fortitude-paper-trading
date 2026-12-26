"""His trading record, summed by code from the closed trades the engine wrote.

Every result is ``ClosedTrade.net_paise`` (the engine's ``net_result_paise``:
the price move less every fee, its GST and funding). This module only adds
those up, counts them and picks the largest; it never derives a result of its
own. A reset's closes are left out, as the daily figure leaves them out:
starting again is not a result.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from fortitude_core.timeutil import trading_day_bounds

__all__ = ["Record", "record_of", "week_start"]

_PCT: Final = Decimal("0.1")


@dataclass(frozen=True, slots=True)
class Record:
    trades: int
    result_paise: int
    wins: int
    losses: int
    fees_paise: int
    funding_paise: int
    #: (display name, summed net) for the instrument that made most and least.
    best: tuple[str, int] | None
    worst: tuple[str, int] | None
    biggest_win: Any | None
    biggest_loss: Any | None

    @property
    def win_rate_pct(self) -> Decimal | None:
        if not self.trades:
            return None
        return (Decimal(self.wins) * 100 / self.trades).quantize(_PCT)


def week_start(now: datetime) -> datetime:
    """Monday's trading-day start (00:00 UTC, 05:30 IST) of this week."""
    start, _ = trading_day_bounds(now)
    return start - timedelta(days=start.weekday())


def record_of(trades: Iterable[Any], name: Any = None) -> Record:
    """``name(trade) -> str`` gives the display name used for best and worst."""
    rows: Sequence[Any] = [t for t in trades if getattr(t, "exit_reason", None) != "reset"]
    by_instrument: dict[str, int] = {}
    for t in rows:
        label = name(t) if name else str(t.instrument)
        by_instrument[label] = by_instrument.get(label, 0) + int(t.net_paise)
    ranked = sorted(by_instrument.items(), key=lambda kv: kv[1])
    wins = [t for t in rows if t.net_paise > 0]
    losses = [t for t in rows if t.net_paise < 0]
    return Record(
        trades=len(rows),
        result_paise=sum(int(t.net_paise) for t in rows),
        wins=len(wins),
        losses=len(losses),
        fees_paise=sum(int(t.fees_paise) + int(t.gst_paise) for t in rows),
        funding_paise=sum(int(t.funding_paise) for t in rows),
        best=ranked[-1] if ranked and ranked[-1][1] > 0 else None,
        worst=ranked[0] if ranked and ranked[0][1] < 0 else None,
        biggest_win=max(wins, key=lambda t: t.net_paise, default=None),
        biggest_loss=min(losses, key=lambda t: t.net_paise, default=None),
    )
