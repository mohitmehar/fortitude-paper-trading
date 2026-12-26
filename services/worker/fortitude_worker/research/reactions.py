"""How the instrument behaved after past scheduled events (research panel 3).

Move is measured on our 1-minute closes from the event's minute to 1 h and 24 h
later. An event with no data for a horizon is counted as having none. Fewer than
three events with data: "Not enough past events".
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.moves import move_between
from fortitude_worker.research.ports import CalendarEvent, CalendarSource, MarketData

TWO_DP = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class EventMove:
    event_ts: datetime
    title: str
    move_1h_pct: Decimal | None
    move_24h_pct: Decimal | None


@dataclass(frozen=True, slots=True)
class Horizon:
    n: int
    median_pct: Decimal | None
    low_pct: Decimal | None
    high_pct: Decimal | None
    past_stop: int | None  # how many went past a typical stop
    enough: bool


@dataclass(frozen=True, slots=True)
class EventReactions:
    kind: str
    events: tuple[EventMove, ...]
    h1: Horizon
    h24: Horizon
    latest_event: datetime | None


def summarise(moves: list[Decimal], stop_pct: Decimal | None, min_events: int) -> Horizon:
    n = len(moves)
    if n < min_events:
        return Horizon(n, None, None, None, None, False)
    med = Decimal(statistics.median(moves)).quantize(TWO_DP, ROUND_HALF_UP)
    past = None if stop_pct is None else sum(1 for m in moves if abs(m) > stop_pct)
    return Horizon(n, med, min(moves), max(moves), past, True)


async def event_reactions(
    md: MarketData,
    calendar: CalendarSource,
    symbol: str,
    kind: str,
    now: datetime,
    typical_day_pct: Decimal | None,
    cfg: ResearchConfig,
) -> EventReactions:
    past = [
        e
        for e in await calendar.events(now - timedelta(days=800), now, symbol)
        if e.kind == kind
        and (not e.instruments or symbol in e.instruments)
        and e.ts + timedelta(hours=1) <= now
    ]
    chosen: list[CalendarEvent] = past[-cfg.reaction_events :]
    rows: list[EventMove] = []
    for e in chosen:
        m1 = await move_between(md, symbol, e.ts, e.ts + timedelta(hours=1))
        m24 = (
            await move_between(md, symbol, e.ts, e.ts + timedelta(hours=24))
            if e.ts + timedelta(hours=24) <= now
            else None
        )
        rows.append(EventMove(e.ts, e.title, m1.pct if m1 else None, m24.pct if m24 else None))
    stop = typical_day_pct * cfg.typical_stop_multiple if typical_day_pct is not None else None
    h1 = summarise(
        [r.move_1h_pct for r in rows if r.move_1h_pct is not None], stop, cfg.reaction_min_events
    )
    h24 = summarise(
        [r.move_24h_pct for r in rows if r.move_24h_pct is not None], stop, cfg.reaction_min_events
    )
    return EventReactions(kind, tuple(rows), h1, h24, chosen[-1].ts if chosen else None)
