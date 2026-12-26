"""The research view (T9): five panels per instrument, every figure a ``Stamped``.

No panel shows consensus, targets, ratings or estimates, and none says which way
anything is going. Headlines here are quoted publisher text shown as headline
rows; they are not part of any generated sentence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from fortitude_core.timeutil import IST
from fortitude_worker.news.models import NewsStore
from fortitude_worker.news.view import GDELT_HOME
from fortitude_worker.research.cache import ResearchCache
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.edgar import Filing, FilingStore, utc_midnight
from fortitude_worker.research.fred import (
    FRED_NOTICE,
    SERIES_TITLES,
    MacroStore,
    reading,
)
from fortitude_worker.research.instruments import HEAVYWEIGHTS, META
from fortitude_worker.research.ports import CalendarSource, MarketData
from fortitude_worker.research.reactions import Horizon, event_reactions
from fortitude_worker.research.stamp import Stamped
from fortitude_worker.research.stats import InstrumentStats, compute_stats

OUR_PRICES: Final = "Our prices"
UNAVAILABLE: Final = "Not available right now"


@dataclass(frozen=True, slots=True)
class Panel:
    name: str
    items: dict[str, Any] = field(default_factory=dict)
    note: str | None = None  # an edge-state sentence; never a view on price
    hidden: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "note": self.note,
            "hidden": self.hidden,
            "items": _j(self.items),
        }


def _j(value: Any) -> Any:
    if isinstance(value, Stamped):
        return value.to_json()
    if isinstance(value, dict):
        return {k: _j(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_j(v) for v in value]
    return value


def ours[T](value: T, unit: str, as_of: datetime, now: datetime) -> Stamped[T]:
    return Stamped(value, unit, OUR_PRICES, None, as_of, now)


def today_start(now: datetime) -> datetime:
    """Since 00:00 IST."""
    local = now.astimezone(IST)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


async def _moving(symbol: str, news: NewsStore, cal: CalendarSource, now: datetime) -> Panel:
    last24 = await news.visible(symbol, now - timedelta(hours=24))
    week = await news.visible(symbol, now - timedelta(days=7))
    avg = Decimal(len(week)) / Decimal(7)
    heads = [
        {
            "title": h.title,
            "domain": h.domain,
            "url": h.url,
            "published": Stamped(
                h.title, "headline", f"GDELT · {h.domain}", GDELT_HOME, h.published, h.fetched_at
            ),
        }
        for h in last24[:5]
    ]
    events = (await cal.events(now, now + timedelta(days=30), symbol))[:3]
    return Panel(
        "whats_moving_it",
        {
            "headlines_24h": Stamped(len(last24), "headlines", "GDELT", GDELT_HOME, now, now),
            "daily_average_7d": Stamped(
                avg.quantize(Decimal("0.1")), "headlines a day", "GDELT", GDELT_HOME, now, now
            ),
            "top_headlines": heads,
            "next_events": [
                {
                    "kind": e.kind,
                    "title": e.title,
                    "when": Stamped(
                        e.ts.astimezone(IST).strftime("%d %b %H:%M IST"),
                        "time",
                        "Our calendar",
                        e.source_url,
                        e.updated_at,
                        e.updated_at,
                    ),
                }
                for e in events
            ],
        },
    )


def _behaves(stats: InstrumentStats, now: datetime) -> Panel:
    s = stats
    items: dict[str, Any] = {}
    pairs = (
        ("typical_day_move", s.typical_day_pct, "%"),
        ("typical_hour_move", s.typical_hour_pct, "%"),
        ("today_move", s.today_pct, "%"),
        ("funding_now", s.funding_now_paise_per_day, "paise a day on Rs 10,000"),
        ("funding_7d_mean", s.funding_7d_paise_per_day, "paise a day on Rs 10,000"),
        ("open_interest_now", s.oi_now_paise, "paise at the mark"),
        ("open_interest_7d_ago", s.oi_7d_ago_paise, "paise at the mark"),
    )
    for key, value, unit in pairs:
        if value is not None:
            items[key] = ours(value, unit, s.as_of, now)
    return Panel("how_it_behaves", items)


def _horizon(h: Horizon, as_of: datetime, now: datetime) -> dict[str, Any]:
    out: dict[str, Any] = {"n": ours(h.n, "events", as_of, now)}
    if not h.enough:
        out["note"] = "Not enough past events"
        return out
    assert h.median_pct is not None
    assert h.low_pct is not None
    assert h.high_pct is not None
    out["median"] = ours(h.median_pct, "%", as_of, now)
    out["low"] = ours(h.low_pct, "%", as_of, now)
    out["high"] = ours(h.high_pct, "%", as_of, now)
    if h.past_stop is not None:
        out["went_past_a_typical_stop"] = ours(h.past_stop, "events", as_of, now)
    return out


async def _past_reactions(
    md: MarketData,
    cal: CalendarSource,
    symbol: str,
    now: datetime,
    typical_day: Decimal | None,
    cfg: ResearchConfig,
) -> Panel:
    items: dict[str, Any] = {}
    for kind in META[symbol].event_kinds:
        r = await event_reactions(md, cal, symbol, kind, now, typical_day, cfg)
        if not r.events:
            items[kind] = {"note": "Not enough past events"}
            continue
        as_of = r.latest_event or now
        items[kind] = {
            "after_1h": _horizon(r.h1, as_of, now),
            "after_24h": _horizon(r.h24, as_of, now),
        }
    return Panel("past_event_reactions", items)


def _filing_row(f: Filing, fetched_at: datetime) -> dict[str, Any]:
    return {
        "form": f.form,
        "filed": Stamped(
            f.filed.isoformat(), "filed", "SEC EDGAR", f.url, utc_midnight(f.filed), fetched_at
        ),
    }


async def _filings(
    symbol: str, cal: CalendarSource, store: FilingStore, now: datetime, cfg: ResearchConfig
) -> Panel:
    meta = META[symbol]
    earnings = [
        e
        for e in await cal.events(now - timedelta(days=120), now + timedelta(days=120))
        if e.kind == "earnings"
    ]
    names = (meta.word.upper(), *HEAVYWEIGHTS) if meta.cik is None else (meta.word.upper(),)
    mine = [
        e
        for e in earnings
        if symbol in e.instruments
        or (meta.cik is None and any(n in e.title.upper() for n in names))
    ]
    nxt = next((e for e in mine if e.ts > now), None)
    last = next((e for e in reversed(mine) if e.ts <= now), None)

    def when(e: Any) -> dict[str, Any]:
        return {
            "title": e.title,
            "when": Stamped(
                e.ts.astimezone(IST).strftime("%d %b %Y"),
                "date",
                "Our calendar",
                e.source_url,
                e.updated_at,
                e.updated_at,
            ),
        }

    items: dict[str, Any] = {
        "next_earnings": when(nxt) if nxt else {"note": "Next earnings: not entered yet"},
        "last_earnings": when(last) if last else {"note": "Last earnings: not entered yet"},
    }
    if meta.cik is None:
        return Panel("filings_and_earnings", items, note="Index: see heavyweights' earnings dates")
    got = store.get(meta.cik)
    if got is None or now - got[1] >= cfg.edgar_max_stale:
        return Panel("filings_and_earnings", items, note=UNAVAILABLE)
    filings, fetched = got
    items["filings"] = [_filing_row(f, fetched) for f in filings[:3]]
    return Panel("filings_and_earnings", items)


def _macro(symbol: str, store: MacroStore, now: datetime, cfg: ResearchConfig) -> Panel:
    if not cfg.fred_enabled:
        return Panel("macro", note=UNAVAILABLE, hidden=True)
    items: dict[str, Any] = {}
    for sid in META[symbol].fred:
        got = store.get(sid)
        if got is None or now - got[1] >= cfg.fred_max_stale:
            continue
        r = reading(sid, got[0])
        if r is None:
            continue
        url = f"https://fred.stlouisfed.org/series/{sid}"
        src = f"FRED {sid}"
        row: dict[str, Any] = {
            "title": SERIES_TITLES[sid],
            "latest": Stamped(
                r.latest.value, "value", src, url, utc_midnight(r.latest.day), got[1]
            ),
        }
        if r.change is not None and r.month_ago is not None:
            row["change_1m"] = Stamped(
                r.change, "change", src, url, utc_midnight(r.latest.day), got[1]
            )
        items[sid] = row
    if not items:
        return Panel("macro", note=UNAVAILABLE, hidden=True)
    return Panel("macro", items, note=FRED_NOTICE)


@dataclass(frozen=True, slots=True)
class ResearchView:
    instrument: str
    panels: list[Panel]

    def to_json(self) -> dict[str, Any]:
        return {"instrument": self.instrument, "panels": [p.to_json() for p in self.panels]}


@dataclass
class ResearchDeps:
    md: MarketData
    calendar: CalendarSource
    news: NewsStore
    filings: FilingStore
    macro: MacroStore
    cache: ResearchCache
    cfg: ResearchConfig


async def build_research_view(deps: ResearchDeps, symbol: str, now: datetime) -> ResearchView:
    if symbol not in META:
        raise KeyError(symbol)
    cfg = deps.cfg

    async def load_stats() -> tuple[InstrumentStats, datetime]:
        return await compute_stats(deps.md, symbol, now, today_start(now)), now

    cached = await deps.cache.get(
        "stats", symbol, load_stats, timedelta(minutes=60), cfg.stats_max_stale
    )
    panels = [await _moving(symbol, deps.news, deps.calendar, now)]
    if cached is None:
        panels.append(Panel("how_it_behaves", note=UNAVAILABLE, hidden=True))
        typical = None
    else:
        stats: InstrumentStats = cached.payload
        panels.append(_behaves(stats, now))
        typical = stats.typical_day_pct
    panels.append(await _past_reactions(deps.md, deps.calendar, symbol, now, typical, cfg))
    panels.append(await _filings(symbol, deps.calendar, deps.filings, now, cfg))
    panels.append(_macro(symbol, deps.macro, now, cfg))
    return ResearchView(symbol, panels)
