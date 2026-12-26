"""The news view (S16 / T5): visible headlines, newest first, with the move since.

A figure is a ``Stamped``; a row with no source, domain or publish time cannot be
constructed. "Move since" is a plain fact and is never coloured good or bad, and
the view carries the fixed caption that it is not a cause.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

from fortitude_core.timeutil import format_ist
from fortitude_worker.news.models import NewsItem, NewsStore
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.instruments import META
from fortitude_worker.research.moves import move_since, paise_on_ten_thousand
from fortitude_worker.research.ports import MarketData
from fortitude_worker.research.stamp import Stamped

CAPTION: Final = "Move since published, not a cause"
GDELT_HOME: Final = "https://www.gdeltproject.org/"
STALE_PRICE_SECONDS: Final = 30
Freshness = Literal["fresh", "grey", "hidden"]


def news_ref(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class NewsRow:
    ref: str
    instrument: str
    title: str
    domain: str
    url: str
    published: Stamped[str]  # the headline's own stamp: GDELT, publish time
    move_since: Stamped[Decimal] | None
    move_rupees_on_10k: Stamped[int] | None
    price_age_s: int | None

    def __post_init__(self) -> None:
        if not (self.domain and self.url and self.title):
            raise ValueError("a headline row needs a title, a domain and a link")

    def stale_price_note(self) -> str | None:
        if self.price_age_s is not None and self.price_age_s > STALE_PRICE_SECONDS:
            return f"price {self.price_age_s} s old"
        return None

    def to_json(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "instrument": self.instrument,
            "title": self.title,
            "domain": self.domain,
            "url": self.url,
            "published": self.published.to_json(),
            "move_since": self.move_since.to_json() if self.move_since else None,
            "move_rupees_on_10k": (
                self.move_rupees_on_10k.to_json() if self.move_rupees_on_10k else None
            ),
            "stale_price_note": self.stale_price_note(),
            "trade_this": trade_this(self.instrument, self.ref, self.title),
        }


def trade_this(instrument: str, ref: str, title: str) -> dict[str, Any]:
    """Opens chart trading with no direction. The headline becomes the neutral 'Why' line."""
    return {
        "route": f"/trade/chart/{instrument}?src=news&news_id={ref}",
        "direction": None,
        "why": f"From a headline: {title}",
        "simple_ticket_route": f"/trade/ticket/{instrument}?src=news&news_id={ref}",
    }


@dataclass(frozen=True, slots=True)
class NewsView:
    rows: list[NewsRow] = field(default_factory=list)
    freshness: dict[str, Freshness] = field(default_factory=dict)
    updated_note: dict[str, str] = field(default_factory=dict)
    empty: dict[str, str] = field(default_factory=dict)
    caption: str = CAPTION

    def to_json(self) -> dict[str, Any]:
        return {
            "rows": [r.to_json() for r in self.rows],
            "freshness": self.freshness,
            "updated_note": self.updated_note,
            "empty": self.empty,
            "caption": self.caption,
        }


def freshness_of(last_ok: datetime | None, now: datetime, cfg: ResearchConfig) -> Freshness:
    if last_ok is None or now - last_ok >= cfg.news_hide_after:
        return "hidden"
    return "grey" if now - last_ok >= cfg.news_grey_after else "fresh"


async def build_news_view(
    store: NewsStore,
    md: MarketData,
    instruments: list[str] | None,
    now: datetime,
    cfg: ResearchConfig | None = None,
) -> NewsView:
    cfg = cfg or ResearchConfig()
    symbols = instruments or list(META)
    rows: list[NewsRow] = []
    fresh: dict[str, Freshness] = {}
    notes: dict[str, str] = {}
    empty: dict[str, str] = {}
    for symbol in symbols:
        if symbol not in META:
            continue
        last_ok = await store.last_success(symbol)
        state = freshness_of(last_ok, now, cfg)
        fresh[symbol] = state
        if state == "hidden":
            empty[symbol] = "Headlines are not available right now"
            continue
        if state == "grey" and last_ok is not None:
            notes[symbol] = f"Updated {int((now - last_ok).total_seconds() // 60)} min ago"
        items = (await store.visible(symbol, now - cfg.news_window))[: cfg.news_per_instrument]
        if not items:
            empty[symbol] = "No new headlines in the last 48 hours"
        for it in items:
            rows.append(await _row(md, symbol, it, now))
    rows.sort(key=lambda r: r.published.as_of, reverse=True)
    return NewsView(rows, fresh, notes, empty)


async def _row(md: MarketData, symbol: str, it: NewsItem, now: datetime) -> NewsRow:
    res = await move_since(md, symbol, it.published, now)
    move = rupees = None
    age = None
    if res is not None:
        m, age = res
        move = Stamped(m.pct, "%", "Our prices", None, m.end, now)
        rupees = Stamped(
            paise_on_ten_thousand(m.pct), "paise on Rs 10,000", "Our prices", None, m.end, now
        )
    return NewsRow(
        ref=news_ref(it.url),
        instrument=symbol,
        title=it.title,
        domain=it.domain,
        url=it.url,
        published=Stamped(
            format_ist(it.published),
            "time",
            f"GDELT · {it.domain}",
            GDELT_HOME,
            it.published,
            it.fetched_at,
        ),
        move_since=move,
        move_rupees_on_10k=rupees,
        price_age_s=age,
    )
