"""The eight read-only research tools (also reused by Module 9).

Each handler only reads and returns stamped JSON. The registry is the gateway's
own, so it refuses any name containing an order, shell, SQL or write word and
anything not declared read-only (rule 3). No other tool may be added without
changing the expected list in the registry test.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Final

from fortitude_core.model_gateway import ReadOnlyTool, ToolRegistry
from fortitude_worker.news.models import NewsStore
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.edgar import FilingStore
from fortitude_worker.research.fred import MacroStore, reading
from fortitude_worker.research.instruments import META
from fortitude_worker.research.moves import move_between
from fortitude_worker.research.ports import CalendarSource, MarketData
from fortitude_worker.research.reactions import event_reactions

TOOL_NAMES: Final = (
    "get_candles_summary",
    "get_calendar",
    "get_event_reactions",
    "get_filings",
    "get_funding_oi",
    "get_headlines",
    "get_macro",
    "get_price_move",
)
_SYMBOL: Final = {"type": "object", "properties": {"instrument": {"type": "string"}}}


def build_registry(
    *,
    md: MarketData,
    calendar: CalendarSource,
    news: NewsStore,
    filings: FilingStore,
    macro: MacroStore,
    clock: Any,
    cfg: ResearchConfig,
) -> ToolRegistry:
    """``clock`` is a zero-argument callable returning an aware ``datetime``."""
    reg = ToolRegistry()

    async def price_move(instrument: str, hours: int = 24) -> dict[str, Any]:
        now: datetime = clock()
        m = await move_between(md, instrument, now - timedelta(hours=hours), now)
        return (
            {"pct": str(m.pct), "from": m.start.isoformat(), "to": m.end.isoformat()} if m else {}
        )

    async def candles(instrument: str, hours: int = 24) -> dict[str, Any]:
        now: datetime = clock()
        bars = await md.bars(instrument, "1h", now - timedelta(hours=hours), now)
        return {"bars": len(bars), "as_of": now.isoformat()}

    async def headlines(instrument: str, hours: int = 24) -> dict[str, Any]:
        now: datetime = clock()
        rows = await news.visible(instrument, now - timedelta(hours=hours))
        return {
            "headlines": [
                {"title": r.title, "domain": r.domain, "at": r.published.isoformat()}
                for r in rows[:5]
            ]
        }

    async def calendar_tool(instrument: str, days: int = 7) -> dict[str, Any]:
        now: datetime = clock()
        rows = await calendar.events(now, now + timedelta(days=days), instrument)
        return {
            "events": [{"kind": e.kind, "title": e.title, "at": e.ts.isoformat()} for e in rows]
        }

    async def filings_tool(instrument: str) -> dict[str, Any]:
        cik = META[instrument].cik
        got = filings.get(cik) if cik else None
        return {
            "filings": []
            if got is None
            else [{"form": f.form, "filed": f.filed.isoformat(), "url": f.url} for f in got[0][:3]]
        }

    async def macro_tool(series_id: str) -> dict[str, Any]:
        got = macro.get(series_id)
        r = reading(series_id, got[0]) if got else None
        return {} if r is None else {"date": r.latest.day.isoformat(), "value": str(r.latest.value)}

    async def funding_oi(instrument: str) -> dict[str, Any]:
        now: datetime = clock()
        f = await md.funding(instrument, now - timedelta(days=7))
        oi = await md.open_interest(instrument, now)
        return {
            "funding_points": len(f),
            "open_interest_contracts": str(oi.contracts) if oi else None,
        }

    async def reactions(instrument: str, kind: str) -> dict[str, Any]:
        now: datetime = clock()
        r = await event_reactions(md, calendar, instrument, kind, now, None, cfg)
        return {
            "n_1h": r.h1.n,
            "median_1h_pct": str(r.h1.median_pct) if r.h1.median_pct is not None else None,
        }

    specs = (
        ("get_price_move", "Price move over a window, from our prices.", price_move),
        ("get_candles_summary", "How many hourly bars we hold for a window.", candles),
        ("get_headlines", "Screened headlines for an instrument.", headlines),
        ("get_calendar", "Scheduled events for an instrument.", calendar_tool),
        ("get_filings", "Latest SEC filing metadata.", filings_tool),
        ("get_macro", "Latest macro series reading.", macro_tool),
        ("get_funding_oi", "Funding and open interest summary.", funding_oi),
        ("get_event_reactions", "Past reactions to an event kind.", reactions),
    )
    for name, description, handler in specs:
        reg.register(ReadOnlyTool(name, description, _SYMBOL, handler, read_only=True))
    return reg
