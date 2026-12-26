"""The fact pack: code assembles the window, the model never sees anything else (D6).

A fact is a sentence code wrote from a value code computed, with its source and
time. The pack holds the price move in the window, the headlines in it, the
scheduled events in it, and how the instrument behaved after similar events.
Nothing in it is a cause, a direction or a target: headlines that state one are
left out (``headline_ok``), and the news view, which shows headlines as
published rows, is unaffected.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal

from fortitude_core.market_hours import EXCHANGE_TZ
from fortitude_core.timeutil import IST
from fortitude_worker.news.models import NewsStore
from fortitude_worker.news.view import GDELT_HOME
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.filter import headline_ok, numbers_in
from fortitude_worker.research.instruments import META
from fortitude_worker.research.moves import move_between
from fortitude_worker.research.ports import CalendarSource, MarketData
from fortitude_worker.research.reactions import event_reactions
from fortitude_worker.research.stamp import Stamped

FactKind = Literal["move", "headline_count", "headline", "event", "upcoming", "reaction"]
TITLE_CAP: Final = 100


@dataclass(frozen=True, slots=True)
class Window:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError("a window must end after it starts")


@dataclass(frozen=True, slots=True)
class Fact:
    id: str
    kind: FactKind
    text: str  # written by code from the stamped value
    stamp: Stamped[str]
    numbers: frozenset[str]
    at: datetime  # the time the fact is about, for ordering

    def __post_init__(self) -> None:
        if not self.id.startswith("F"):
            raise ValueError("fact ids are F1, F2...")


@dataclass(frozen=True, slots=True)
class FactPack:
    instrument: str
    window: Window
    facts: tuple[Fact, ...]
    intent: str

    def get(self, fact_id: str) -> Fact | None:
        return next((f for f in self.facts if f.id == fact_id), None)

    @property
    def digest(self) -> str:
        body = "|".join(f"{f.id}:{f.text}:{f.stamp.as_of.isoformat()}" for f in self.facts)
        return hashlib.sha256(f"{self.instrument}|{self.intent}|{body}".encode()).hexdigest()[:16]


def default_window(symbol: str, now: datetime) -> Window:
    """Today = since 00:00 IST, or since the last US close for the US-session names.

    (Assumption) the last US close is the most recent weekday 16:00 New York time;
    a US holiday is not subtracted here.
    """
    local = now.astimezone(IST)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if symbol == "XAUTUSD":
        return Window(midnight, now)
    ny = now.astimezone(EXCHANGE_TZ)
    close = ny.replace(hour=16, minute=0, second=0, microsecond=0)
    if ny < close or ny.weekday() >= 5:
        close -= timedelta(days=1)
    while close.weekday() >= 5:
        close -= timedelta(days=1)
    return Window(close.astimezone(now.tzinfo), now)


def _t(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%d %b %H:%M")


def _fact(fid: str, kind: FactKind, text: str, stamp: Stamped[str], at: datetime) -> Fact:
    return Fact(fid, kind, text, stamp, frozenset(numbers_in(text)), at)


def _clip(title: str) -> str:
    return title if len(title) <= TITLE_CAP else title[: TITLE_CAP - 1].rstrip() + "…"


def _direction(pct: Decimal) -> str:
    return "was unchanged" if pct == 0 else f"{'rose' if pct > 0 else 'fell'} {abs(pct)}%"


async def build_fact_pack(
    *,
    md: MarketData,
    calendar: CalendarSource,
    news: NewsStore,
    symbol: str,
    window: Window,
    intent: str,
    now: datetime,
    cfg: ResearchConfig,
) -> FactPack:
    meta = META[symbol]
    facts: list[Fact] = []

    def nid() -> str:
        return f"F{len(facts) + 1}"

    if intent == "why_moved":
        move = await move_between(md, symbol, window.start, window.end)
        if move is not None:
            facts.append(
                _fact(
                    nid(),
                    "move",
                    f"{meta.word} {_direction(move.pct)} from {_t(move.start)} to "
                    f"{_t(move.end)} IST",
                    Stamped(str(move.pct), "%", "Our prices", None, move.end, now),
                    move.end,
                )
            )
        heads = [h for h in await news.visible(symbol, window.start) if h.published <= window.end]
        if heads:
            newest = max(h.fetched_at for h in heads)
            facts.append(
                _fact(
                    nid(),
                    "headline_count",
                    f"GDELT carried {len(heads)} headlines about {meta.word} in that window",
                    Stamped(str(len(heads)), "headlines", "GDELT", GDELT_HOME, window.end, newest),
                    window.end,
                )
            )
        for h in [x for x in heads if headline_ok(x.title)][:3]:
            facts.append(
                _fact(
                    nid(),
                    "headline",
                    f'At {_t(h.published)} IST, {h.domain} published "{_clip(h.title)}"',
                    Stamped(
                        h.title,
                        "headline",
                        f"GDELT · {h.domain}",
                        GDELT_HOME,
                        h.published,
                        h.fetched_at,
                    ),
                    h.published,
                )
            )
        events = await calendar.events(window.start, window.end, symbol)
        for e in events[:2]:
            facts.append(
                _fact(
                    nid(),
                    "event",
                    f"{e.title} ({e.kind}) was scheduled for {_t(e.ts)} IST",
                    Stamped(e.title, "event", "Our calendar", e.source_url, e.ts, e.updated_at),
                    e.ts,
                )
            )
        for kind in dict.fromkeys(e.kind for e in events):
            facts += await _reaction_facts(md, calendar, symbol, kind, now, cfg, nid)
            break  # one reaction fact keeps the answer short
    elif intent == "upcoming":
        for e in (await calendar.events(now, now + timedelta(days=7), symbol))[:4]:
            facts.append(
                _fact(
                    nid(),
                    "upcoming",
                    f"{e.title} ({e.kind}) is scheduled for {_t(e.ts)} IST",
                    Stamped(e.title, "event", "Our calendar", e.source_url, e.ts, e.updated_at),
                    e.ts,
                )
            )
    elif intent == "past_reaction":
        for kind in meta.event_kinds[:3]:
            facts += await _reaction_facts(md, calendar, symbol, kind, now, cfg, nid)
    return FactPack(symbol, window, tuple(facts), intent)


async def _reaction_facts(
    md: MarketData,
    calendar: CalendarSource,
    symbol: str,
    kind: str,
    now: datetime,
    cfg: ResearchConfig,
    nid: Callable[[], str],
) -> list[Fact]:
    r = await event_reactions(md, calendar, symbol, kind, now, None, cfg)
    h = r.h1
    if not h.enough or h.median_pct is None or h.low_pct is None or h.high_pct is None:
        return []
    word = META[symbol].word
    text = (
        f"After the last {h.n} {kind} events, {word} moved a median of {h.median_pct}% in the "
        f"following hour (range {h.low_pct}% to {h.high_pct}%)"
    )
    as_of = r.latest_event or now
    return [
        _fact(
            nid(),
            "reaction",
            text,
            Stamped(str(h.median_pct), "%", "Our prices", None, as_of, now),
            as_of,
        )
    ]
