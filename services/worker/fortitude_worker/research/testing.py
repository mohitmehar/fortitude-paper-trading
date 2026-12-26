"""In-memory ports. They define the contract the Postgres adapters must meet."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fortitude_core.model_gateway import CallRecord, RecordingProvider, Tier
from fortitude_worker.news.models import InMemoryNewsStore, NewsItem
from fortitude_worker.research.answer import AnswerDeps
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.gateway import GatewayContext, GatewayWording
from fortitude_worker.research.ports import (
    Bar,
    CalendarEvent,
    FundingPoint,
    OpenInterest,
)
from fortitude_worker.research.service import MemoryAnswerStore, Research


@dataclass
class MemoryMarketData:
    minute: dict[str, list[Bar]] = field(default_factory=dict)
    daily: dict[str, list[Bar]] = field(default_factory=dict)
    hourly: dict[str, list[Bar]] = field(default_factory=dict)
    latest_price: dict[str, tuple[Decimal, datetime]] = field(default_factory=dict)
    funding_points: dict[str, list[FundingPoint]] = field(default_factory=dict)
    oi: dict[str, list[OpenInterest]] = field(default_factory=dict)

    async def bars(self, symbol: str, resolution: str, start: datetime, end: datetime) -> list[Bar]:
        src = {"1m": self.minute, "1d": self.daily, "1h": self.hourly}[resolution]
        return [b for b in src.get(symbol, []) if start <= b.ts < end]

    async def latest(self, symbol: str) -> tuple[Decimal, datetime] | None:
        return self.latest_price.get(symbol)

    async def funding(self, symbol: str, since: datetime) -> list[FundingPoint]:
        return [f for f in self.funding_points.get(symbol, []) if f.ts >= since]

    async def open_interest(self, symbol: str, at: datetime) -> OpenInterest | None:
        older = [o for o in self.oi.get(symbol, []) if o.at <= at]
        return max(older, key=lambda o: o.at) if older else None


@dataclass
class MemoryCalendar:
    rows: list[CalendarEvent] = field(default_factory=list)

    async def events(
        self, start: datetime, end: datetime, instrument: str | None = None
    ) -> list[CalendarEvent]:
        return sorted(
            (
                e
                for e in self.rows
                if start <= e.ts < end and (instrument is None or instrument in e.instruments)
            ),
            key=lambda e: e.ts,
        )


def minute_bars(start: datetime, closes: list[str]) -> list[Bar]:
    """One 1m bar per close; open = previous close (first open = first close)."""
    out: list[Bar] = []
    prev: Decimal | None = None
    for i, c in enumerate(closes):
        close = Decimal(c)
        op = prev if prev is not None else close
        out.append(Bar(start + timedelta(minutes=i), op, max(op, close), min(op, close), close))
        prev = close
    return out


# ---------------------------------------------------------------------------
# A whole scenario, for the tests and the eval harness
# ---------------------------------------------------------------------------
NOW = datetime(2026, 11, 7, 9, 0, tzinfo=UTC)  # 14:30 IST
GOLD = "XAUTUSD"


class StubChecker:
    """Layer 3 stand-in: returns a fixed label (offline evals and tests)."""

    def __init__(self, label: str = "facts_only") -> None:
        self.label_value = label

    async def label(self, draft: str) -> str:
        return self.label_value


def gold_market(close_start: str = "2000.00", close_end: str = "1964.00") -> MemoryMarketData:
    """Gold from 00:00 IST to now: 2000.00 -> 1964.00 is -1.80%. Past CPI reactions seeded."""
    md = MemoryMarketData()
    start = datetime(2026, 11, 6, 18, 30, tzinfo=UTC)
    end = NOW.replace(second=0, microsecond=0)
    md.minute[GOLD] = minute_bars(start, [close_start]) + minute_bars(end, [close_end])
    md.latest_price[GOLD] = (Decimal(close_end), NOW)
    moves = ["0.20", "-0.40", "0.60", "-0.10"]
    for i, m in enumerate(moves):
        ts = datetime(2026, 10, 1 + i * 6, 12, 30, tzinfo=UTC)
        md.minute[GOLD] += minute_bars(ts, ["1000.00"])
        md.minute[GOLD] += minute_bars(
            ts + timedelta(hours=1), [str(Decimal("1000.00") * (1 + Decimal(m) / 100))]
        )
    md.minute[GOLD].sort(key=lambda b: b.ts)
    return md


def gold_calendar() -> MemoryCalendar:
    upd = datetime(2026, 11, 2, tzinfo=UTC)
    rows = [
        CalendarEvent(
            f"p{i}",
            datetime(2026, 10, 1 + i * 6, 12, 30, tzinfo=UTC),
            "CPI",
            (GOLD,),
            "US CPI release",
            "https://www.bls.gov/cpi/",
            upd,
        )
        for i in range(4)
    ]
    rows.append(
        CalendarEvent(
            "today",
            datetime(2026, 11, 7, 8, 30, tzinfo=UTC),
            "CPI",
            (GOLD,),
            "US CPI release",
            "https://www.bls.gov/cpi/",
            upd,
        )
    )
    rows.append(
        CalendarEvent(
            "next",
            datetime(2026, 11, 10, 19, 0, tzinfo=UTC),
            "FOMC",
            (GOLD,),
            "FOMC rate decision",
            "https://www.federalreserve.gov/",
            upd,
        )
    )
    return MemoryCalendar(rows)


def gold_news(extra_titles: list[str] | None = None) -> InMemoryNewsStore:
    store = InMemoryNewsStore()
    titles = ["Gold edges lower as the dollar firms", "Bullion holds near weekly lows"]
    titles += extra_titles or []
    for i, title in enumerate(titles):
        published = datetime(2026, 11, 7, 5 + i, 15, tzinfo=UTC)
        store.items[f"https://news.test/{i}"] = NewsItem(
            f"https://news.test/{i}", title, "news.test", published, (GOLD,), published
        )
    return store


def make_research(
    replies: list[str | Exception],
    *,
    label: str = "facts_only",
    extra_titles: list[str] | None = None,
    classify_draft: bool = True,
) -> tuple[Research, RecordingProvider]:
    """A gold scenario whose model is a script. Real gateway, real validators."""
    provider = RecordingProvider(replies=list(replies))

    async def record(_r: CallRecord) -> None:
        return None

    ctx = GatewayContext(provider, {Tier.SMALL: "small-test"}, lambda: 0, record)
    cfg = ResearchConfig()
    deps = AnswerDeps(GatewayWording(ctx), StubChecker(label) if classify_draft else None, cfg)
    research = Research(
        gold_market(), gold_calendar(), gold_news(extra_titles), deps, MemoryAnswerStore()
    )
    return research, provider
