"""Kisa's read-only tools. Each returns facts whose every value was rendered by code.

A *fact* is ``(id, tool, label, value)``. The id is what the model cites; the
value is what appears in the answer, word for word. Rupees are integer paise
rendered by ``format_paise``; USD prices are ``Decimal``. No tool can change
anything: they read through :class:`KisaReads`, which has four read methods and
nothing else, and through the limits and headlines views the screens use.

Which tools run is decided by code from the question's words (:func:`route`),
not by the model, so a question cannot talk a tool into running.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any, Final, Protocol
from uuid import UUID

import structlog

from fortitude_api.kisa.glossary import GLOSSARY, HOW_TO, PRODUCT, how_to_in, terms_in
from fortitude_api.kisa.history import record_of, week_start
from fortitude_api.kisa.moves import Since, moves_from
from fortitude_api.kisa.overview import (
    HEADLINES,
    NEXT_EVENT,
    REOPEN,
    biggest,
    move_words,
    read_overview,
    when_ist,
)
from fortitude_api.kisa.readings import (
    MAX_PERIOD,
    RANGE_FOR,
    TIMEFRAMES,
    Indicator,
    candles_needed,
    is_old,
    latest,
    parse_indicators,
)
from fortitude_api.kisa.whatif import WhatIf, parse_what_if
from fortitude_core.market_hours import EXCHANGE_TZ, REGULAR_CLOSE, REGULAR_OPEN
from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import format_ist, to_ist, trading_day_bounds
from fortitude_engine.risk.stoprisk import at_risk_if_all_stops_hit_paise, price_move_paise

__all__ = [
    "TOOL_NAMES",
    "Fact",
    "FactPack",
    "KisaEnv",
    "KisaReads",
    "PlainReading",
    "TradingReads",
    "aliases_for",
    "code_reply",
    "gather",
    "instruments_named",
    "move_question_symbol",
    "plain_reading",
    "route",
    "symbol_for",
    "unread",
]

log = structlog.get_logger()

#: Every tool Kisa has. A test pins that none is named like an action.
TOOL_NAMES: Final = (
    "how_fortitude_works",
    "how_to",
    "glossary",
    "account_summary",
    "positions",
    "why_logs",
    "limits",
    "instrument_facts",
    "indicators",
    "market_move",
    "market_overview",
    "market_hours",
    "calendar",
    "history",
    "refusal_why",
    "headlines",
    "what_if",
)

_MAX_FACTS: Final = 40
#: Tools that read through his transaction (one connection): run one at a time.
_TX_TOOLS: Final = frozenset(
    {
        "limits",
        "calendar",
        "market_overview",
        "market_hours",
        "history",
        "refusal_why",
        "headlines",
    }
)


@dataclass(frozen=True, slots=True)
class Fact:
    id: str
    tool: str
    label: str
    value: str
    href: str | None = None
    #: A headline: shown to the model inside an untrusted fence, never as a fact line.
    untrusted: bool = False

    def to_json(self) -> dict[str, Any]:
        # A headline is outside text: Kisa points at it, she never repeats it, so
        # nothing a headline says can reach her answer.
        value = "A stored headline. Open it on the news screen." if self.untrusted else self.value
        return {
            "id": self.id,
            "tool": self.tool,
            "label": self.label,
            "value": value,
            "href": self.href,
        }


@dataclass(slots=True)
class FactPack:
    facts: list[Fact] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    #: Facts that did not fit under the cap, by tool: logged, never silently lost.
    dropped: dict[str, int] = field(default_factory=dict)

    def add(
        self, tool: str, label: str, value: str, *, href: str | None = None, untrusted: bool = False
    ) -> None:
        if len(self.facts) >= _MAX_FACTS:
            self.dropped[tool] = self.dropped.get(tool, 0) + 1
            return
        self.facts.append(Fact(f"f{len(self.facts) + 1}", tool, label, value, href, untrusted))

    def by_id(self) -> dict[str, Fact]:
        return {f.id: f for f in self.facts}

    @property
    def account_facts(self) -> list[Fact]:
        return [f for f in self.facts if f.tool not in ("how_fortitude_works", "glossary")]


class KisaReads(Protocol):
    """What the tools may read about his paper account. Nothing that writes."""

    async def account(self, user_id: UUID) -> Any: ...
    async def positions(self, user_id: UUID) -> list[Any]: ...
    async def orders(self, user_id: UUID, limit: int) -> list[Any]: ...
    async def instruments(self, user_id: UUID) -> list[Any]: ...
    async def candles(self, user_id: UUID, symbol: str, interval: str, range_: str) -> Any: ...


class TradingReads:
    """The trading port, narrowed to its five reads. Holds no reference a tool could misuse."""

    def __init__(self, trading: Any) -> None:
        self._account = trading.account
        self._positions = trading.positions
        self._orders = trading.orders
        self._instruments = trading.instruments
        self._candles = trading.candles

    async def account(self, user_id: UUID) -> Any:
        return await self._account(user_id)

    async def positions(self, user_id: UUID) -> list[Any]:
        return list(await self._positions(user_id))

    async def orders(self, user_id: UUID, limit: int) -> list[Any]:
        return list(await self._orders(user_id, limit))

    async def instruments(self, user_id: UUID) -> list[Any]:
        return list(await self._instruments(user_id))

    async def candles(self, user_id: UUID, symbol: str, interval: str, range_: str) -> Any:
        return await self._candles(user_id, symbol, interval, range_)


@dataclass(slots=True)
class KisaEnv:
    user_id: UUID
    reads: KisaReads
    now: datetime
    limits: Callable[[], Awaitable[Mapping[str, Any] | None]]
    headlines: Callable[[list[str] | None], Awaitable[Mapping[str, Any] | None]]
    #: The curated calendar for the next week (``GET /v1/calendar``'s body), or None.
    calendar: Callable[[str | None], Awaitable[Mapping[str, Any] | None]] | None = None
    #: His closed trades since a moment (None: all), newest first. ``ClosedTrade`` rows.
    closed: Callable[[datetime | None], Awaitable[list[Any]]] | None = None
    #: The why page's document for one order (``GET /v1/orders/{id}/why``), or None.
    order_why: Callable[[str], Awaitable[Mapping[str, Any] | None]] | None = None
    #: The instruments, read once per question and shared by the tools.
    instruments_read: list[Any] | None = None
    #: The question being answered, for a tool that reads more than one name from it.
    question: str = ""


async def _instruments(env: KisaEnv) -> list[Any]:
    if env.instruments_read is None:
        env.instruments_read = list(await env.reads.instruments(env.user_id))
    return env.instruments_read


async def _display_name(env: KisaEnv, symbol: str) -> str:
    try:
        rows = await _instruments(env)
    except Exception:
        return "that instrument"
    return next((str(r.display_name) for r in rows if r.symbol == symbol), "that instrument")


# --- rendering ---------------------------------------------------------------


def _rs(paise: int | None) -> str:
    return "not known" if paise is None else format_paise(Paise(int(paise)))


def _usd(value: Decimal | None) -> str:
    if value is None:
        return "none"
    return f"${format(value.normalize(), ',f')}"


def _side(side: str) -> str:
    return {"long": "long (buy)", "short": "short (sell)", "buy": "buy", "sell": "sell"}.get(
        str(side), str(side)
    )


# --- routing ------------------------------------------------------------------

#: What a trader calls each instrument -> the start of its symbol. Display names
#: ("nasdaq 100", "s&p 500") are here because the app asks with them itself
#: (position nudges ask "What is my stop on <name>?").
_ALIASES: Final = {
    "gold": "XAU",
    "xau": "XAU",
    "silver": "SLV",
    "slv": "SLV",
    "oil": "OIL",
    "crude": "OIL",
    "uso": "OIL",
    "nasdaq 100": "QQQ",
    "nasdaq-100": "QQQ",
    "nasdaq": "QQQ",
    "qqq": "QQQ",
    "s&p 500": "SPY",
    "s&p500": "SPY",
    "s&p": "SPY",
    "sp500": "SPY",
    "sp 500": "SPY",
    "s and p": "SPY",
    "spy": "SPY",
    "nvidia": "NVDA",
    "nvda": "NVDA",
    "tesla": "TSLA",
    "tsla": "TSLA",
    "apple": "AAPL",
    "aapl": "AAPL",
    # Hindi names, so a follow-up ("aur chandi?") swaps the market in his own words.
    "sona": "XAU",
    "sone": "XAU",
    "सोना": "XAU",
    "chandi": "SLV",
    "chaandi": "SLV",
    "चांदी": "SLV",
    "kaccha tel": "OIL",
    "kachcha tel": "OIL",
    "tel": "OIL",
    "तेल": "OIL",
}


def _has(phrase: str, text: str) -> bool:
    """``phrase`` as whole words: 'oil' is not in 'spoil', 'spy' is not in 'spyware'."""
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None


_ACCOUNT: Final = re.compile(
    r"\b(balance|account|equity|free|cash|how much|money|capital|funds|"
    r"made|doing|performance|overall|portfolio)\b",
    re.I,
)
_PNL: Final = re.compile(
    r"(?<![a-z])(p&l|p & l|pnl|p/l)(?![a-z])|\b(profit|loss|losses|up or down|am i up|am i down|"
    r"winning|unreali[sz]ed|lost|gained)\b",
    re.I,
)
#: "open" alone is not here: "is the market open?" is not about his positions.
_POSITIONS: Final = re.compile(
    r"\b(position|positions|holding|holdings|stop|stops|target|targets|liquidat\w*|"
    r"forced close|exposure|leverage|margin|protected|my trades?|open trades?|"
    r"what i hold|i hold|have open|got open)\b",
    re.I,
)
_ORDERS: Final = re.compile(
    r"\b(order|orders|fill|filled|fills|reject\w*|cancel\w*|why (did|was|is|wasn)|blocked|"
    r"refused|entry|entries|trade history|last trade|why-log|why log)\b",
    re.I,
)
_LIMITS: Final = re.compile(
    r"\b(limit|limits|most i can lose|daily loss|cooldown|cool-down|cool down|guard|guards|"
    r"stop-?outs?|trades (a|per) day|max\w*|allowed|cap|lose|losing|at risk|risk|down)\b",
    re.I,
)
#: "at risk" and "if every stop hits" are the positions' total too.
_AT_RISK: Final = re.compile(
    r"\b(at risk|every stop|all (my )?stops|all stops|if (my )?stops? (hit|are hit|get hit)|"
    r"most i (can|could) lose|lose)\b",
    re.I,
)
_NEWS: Final = re.compile(
    r"\b(news|headline|headlines|happened|happening|why did|move|moved|moving|jump\w*|"
    r"drop\w*|fell|rose|spike\w*|event|events)\b",
    re.I,
)
#: Words that ask about an instrument itself, not his position in it.
_INSTRUMENT: Final = re.compile(
    r"\b(price|prices|fee|fees|funding|open|opens|closed|close[sd]? at|hours|tick|contract|"
    r"contracts|trade|trading|worth|cost|mark|market|session|leverage)\b",
    re.I,
)


#: "When does the market open?": the session, not one instrument.
_MARKET: Final = re.compile(
    r"\b(market|markets|session|hours|open|opens|opening|closed|closes|closing)\b", re.I
)
#: Which instruments speak for a market named by no instrument: the US session
#: (the S&P 500 tracker trades it) and gold, which has its own weekend rule.
_SESSION_STEMS: Final = ("SPY", "XAU")


#: How an instrument moved today: code computes it from the stored candles.
_MOVE: Final = re.compile(
    r"\b(move|moved|moving|change|changed|today|day high|day low|high|low|range|"
    r"up or down|gain\w*|fell|falls?|falling|rose|rises?|rising|climb\w*|slid\w*|jump\w*|drop\w*|"
    r"how did .{0,20}do|"
    r"volatil\w*|swings?|typical\w*|usually|this week|last week|7 days?|seven days|"
    r"24 ?h\w*|yesterday|compare|performance)\b",
    re.I,
)
#: The US session's hours.
_HOURS: Final = re.compile(
    r"\b(market hours|trading hours|session|nyse|wall street|new york)\b"
    r"|\b(us|american|stock) (market|markets|session)\b"
    r"|\bwhen (does|do|will|is) .{0,30}\b(open|opens|close|closes|start|starts)\b",
    re.I,
)
_CALENDAR: Final = re.compile(
    r"\b(this week|next week|coming up|coming|upcoming|calendar|schedule|scheduled|events?|"
    r"fomc|cpi|inflation|jobs report|payrolls|nfp|fed|earnings|opec|eia|rbi|data release)\b",
    re.I,
)


#: "Why did gold move?", "what happened to silver today": the D6 question.
_WHY_MOVE: Final = re.compile(
    r"\b(why (did|is|has|was|were)|what happened|what moved|what('s| is) (behind|driving)|"
    r"reason for|what caused|explain the move)\b",
    re.I,
)


def move_question_symbol(question: str, symbols: Sequence[str]) -> str | None:
    """The one instrument a "what happened around the move" question names, else None."""
    named = _instruments_named(question, symbols)
    if len(named) == 1 and _WHY_MOVE.search(question) and _MOVE.search(question + " move"):
        return named[0]
    return None


#: His record: closed trades, results over a period, win rate, fees.
_HISTORY: Final = re.compile(
    r"\b(closed|history|past trades|trade history|win rate|winning rate|hit rate|wins?|"
    r"losses|record|track record|this week|last week|all time|all-time|overall|so far|"
    r"best|worst|fees (paid|have i|did i)|paid in fees|how much (have i|did i) (made|make|lose|"
    r"lost|earn|earned)|made so far|lost so far|stopped out|stop (hit|was hit|got hit|"
    r"triggered)|why did my stop|results?)\b"
    r"|(?<![a-z])(p&l|pnl)(?![a-z])",
    re.I,
)
_REJECTED: Final = re.compile(
    r"\b(reject\w*|refused|blocked|denied|didn'?t (go through|fill|place)|not placed|"
    r"why (was|did|is) my (order|trade|entry))\b",
    re.I,
)


def aliases_for(symbol: str) -> list[str]:
    """The words that name ``symbol``: its aliases and the symbol itself."""
    words = [w for w, stem in _ALIASES.items() if symbol.upper().startswith(stem)]
    return [*words, symbol.lower()]


def instruments_named(question: str, symbols: Sequence[str]) -> list[str]:
    """The instruments a text names, at most two (the router's own reading)."""
    return _instruments_named(question, symbols)


def _instruments_named(question: str, symbols: Sequence[str]) -> list[str]:
    q = question.lower()
    out: list[str] = []
    # Longest alias first, so "nasdaq 100" is matched before "nasdaq".
    for word in sorted(_ALIASES, key=len, reverse=True):
        if _has(word, q):
            stem = _ALIASES[word]
            out += [s for s in symbols if s.upper().startswith(stem) and s not in out]
    for s in symbols:
        if _has(s.lower(), q) and s not in out:
            out.append(s)
    return out[:2]


def _without_names(question: str, words: Sequence[str]) -> str:
    """The question with instrument names taken out, so "S&P 500 RSI" is not an RSI of 500."""
    for word in sorted(words, key=len, reverse=True):
        question = re.sub(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", " ", question, flags=re.I)
    return question


def route(question: str, symbols: Sequence[str]) -> list[tuple[str, str | None]]:
    """Which tools run for this question, and on which instrument or term. Code decides.

    The order is the order facts are added, and the pack holds at most
    ``_MAX_FACTS``: what answers the question directly (how-to, a term, his
    limits, the instrument) goes before the long per-position list.
    """
    if parse_what_if(question) is not None:
        return [("what_if", None)]
    plan: list[tuple[str, str | None]] = [("how_fortitude_works", None)]
    topics = how_to_in(question)
    plan += [("how_to", topic) for topic in topics]
    terms = terms_in(question)
    plan += [("glossary", term) for term in terms]
    named = _instruments_named(question, symbols)
    asked: list[tuple[str, str | None]] = []
    overview = None if named else read_overview(question)
    if overview is not None:
        # All the markets at once. The words that asked for it ("doing", "movers")
        # are taken out, so they cannot also be read as a question about his account.
        asked.append(("market_overview", None))
        question = overview.rest
    if parse_indicators(_without_names(question, list(_ALIASES))).indicators:
        asked += [("indicators", symbol) for symbol in named]
    if _ACCOUNT.search(question):
        asked.append(("account_summary", None))
    if _LIMITS.search(question):
        asked.append(("limits", None))
    session = not named and bool(_MARKET.search(question))
    if session:
        # The engine's own open/closed and next-open times, holidays included.
        for stem in _SESSION_STEMS:
            hit = next((s for s in symbols if s.upper().startswith(stem)), None)
            if hit is not None:
                asked.append(("instrument_facts", hit))
    for symbol in named:
        # Named with a word about the instrument itself ("gold fees", "is oil
        # open"), or named alone: its facts. Named in a question about his
        # position ("my stop on gold"): the position, filtered, is the answer.
        if _INSTRUMENT.search(question) or not (
            _POSITIONS.search(question) or _PNL.search(question)
        ):
            asked.append(("instrument_facts", symbol))
    if _POSITIONS.search(question) or _PNL.search(question) or _AT_RISK.search(question):
        asked.append(("positions", named[0] if len(named) == 1 else None))
    if _HISTORY.search(question):
        asked.append(("history", named[0] if len(named) == 1 else None))
    if _ORDERS.search(question):
        asked.append(("why_logs", None))
    if _REJECTED.search(question):
        asked.append(("refusal_why", None))
    for symbol in named:
        if _MOVE.search(question) or _UPDATE_WORDS.search(question):
            asked.append(("market_move", symbol))
    if _HOURS.search(question) or session:
        asked.append(("market_hours", None))
    if _CALENDAR.search(question):
        asked.append(("calendar", named[0] if len(named) == 1 else None))
    if _NEWS.search(question):
        asked.append(("headlines", named[0] if named else None))
    plan += asked
    if not asked and not terms and not topics:
        # Nothing about his account, a term or a how-to was named: the overview.
        plan += [("account_summary", None), ("positions", None)]
    return plan


# --- a plain reading: "gold RSI", "silver price now" -----------------------------

_PRICE_WORDS: Final = re.compile(
    r"\b(mark price|prices?|trading at|quote)\b|\bhow much (is|are)\b|\brate\b", re.I
)
_FUNDING_WORDS: Final = re.compile(r"\bfunding( rate)?\b", re.I)
_HIGH_LOW_WORDS: Final = re.compile(r"\b(day'?s? )?(high|low)\b", re.I)
_MOVE_WORDS: Final = re.compile(
    r"\b(how much )?(did|has|is)?\s*(move|moved|change|changed|falls?|fell|fallen|dropped|"
    r"rises?|rose|risen|gained|up|down)\b",
    re.I,
)
#: "Gold update", "how is gold doing": its price and its move today.
_UPDATE_WORDS: Final = re.compile(r"\b(market )?updates?\b|\bdoing\b", re.I)
#: Words that add nothing to a request for every market.
_OVERVIEW_FILLER: Final = re.compile(
    r"\b(quick|full|daily|short|brief|all|eight|every|so far|any|there|have|has|did)\b", re.I
)
#: Words that add nothing to a request for a reading. Anything else left over
#: ("why", "if", "yesterday", "my", a number) makes it a question for the model.
_FILLER: Final = re.compile(
    r"\b(what|whats|what's|what is|is|are|the|a|an|of|for|on|in|at|and|also|about|how|"
    r"tell|show|give|me|please|pls|kisa|hey|hi|can|could|you|check|get|"
    r"current|currently|now|right|live|latest|today|today's|todays|moment|"
    r"value|values|level|levels|reading|readings|indicators?|charts?|candles?|timeframe|"
    r"s)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class PlainReading:
    """A question that asks only for figures code already has, so code answers it alone."""

    price: bool
    funding: bool
    move: bool
    high_low: bool
    indicators: bool
    #: Every market at once; ``movers`` puts the biggest moves first.
    overview: bool = False
    movers: bool = False
    what_if: bool = False

    def wants(self, fact: Fact) -> bool:
        if fact.tool == "what_if":
            return self.what_if
        if fact.tool == "market_overview":
            return self.overview
        if fact.tool == "indicators":
            return self.indicators
        if fact.tool == "instrument_facts":
            return (self.price and fact.label.endswith((" mark price", " price is not live"))) or (
                self.funding and fact.label.endswith(" funding rate")
            )
        if fact.tool == "market_move":
            return (
                self.move and (" move since " in fact.label or fact.label.endswith("move today"))
            ) or (self.high_low and fact.label.endswith((" high today", " low today")))
        return False


def plain_reading(question: str, symbols: Sequence[str] | None = None) -> PlainReading | None:
    """What a bare request for live figures asks for, or None if it asks anything more.

    Deliberately narrow: a market (or all of them, "market update"), a figure,
    and no word left over that could change the meaning. "Gold RSI" is one;
    "buy gold when RSI is under 30", "gold RSI yesterday" and "why did gold
    move" are not. ``symbols`` is left out by a caller that only needs the yes
    or no (Chat trade's reader).
    """
    if parse_what_if(question) is not None:
        return PlainReading(False, False, False, False, False, what_if=True)
    known = list(dict.fromkeys(_ALIASES.values())) if symbols is None else symbols
    named = _instruments_named(question, known)
    overview = None if named else read_overview(question)
    if overview is not None:
        left = _FILLER.sub(" ", _OVERVIEW_FILLER.sub(" ", overview.rest))
        if re.search(r"[A-Za-z0-9%$₹]", left):
            return None
        return PlainReading(
            False, False, False, False, False, overview=True, movers=overview.movers
        )
    if not named or _WHY_MOVE.search(question):
        return None
    return _figures(question, [word for symbol in named for word in aliases_for(symbol)])


def _figures(question: str, names: Sequence[str]) -> PlainReading | None:
    """The figures a question asks for once the market's ``names`` are taken out."""
    asked = parse_indicators(_without_names(question.replace("\u2019", "'"), names))
    rest = re.sub(r"\bit\b", " ", asked.rest, flags=re.I)

    def take(words: re.Pattern[str]) -> bool:
        nonlocal rest
        hit = bool(words.search(rest))
        rest = words.sub(" ", rest)
        return hit

    funding, price = take(_FUNDING_WORDS), take(_PRICE_WORDS)
    # "Is gold's RSI high?" asks what a reading means, not for the day's high.
    high_low = not asked.indicators and take(_HIGH_LOW_WORDS)
    move = not asked.indicators and take(_MOVE_WORDS)
    if not asked.indicators and take(_UPDATE_WORDS):
        price = move = True
    if not (asked.indicators or funding or price or high_low or move):
        return None
    if re.search(r"[A-Za-z0-9%$₹]", _FILLER.sub(" ", rest)):
        return None
    return PlainReading(price, funding, move, high_low, bool(asked.indicators))


# --- when code can tell it needs one more word, or has nothing to read ------------

_MARKETS_LIST: Final = "gold, silver, oil, the Nasdaq 100, the S&P 500, Nvidia, Tesla or Apple"
WHICH_MARKET: Final = f"Which market? Say {_MARKETS_LIST}."
#: What traders ask for that is not here. The name shown is code's, never his text.
_ELSEWHERE: Final = {
    "bitcoin": "Bitcoin", "btc": "Bitcoin", "ethereum": "Ethereum", "eth": "Ethereum",
    "solana": "Solana", "xrp": "XRP", "dogecoin": "Dogecoin", "doge": "Dogecoin",
    "crypto": "Crypto", "nifty": "The Nifty", "nifty 50": "The Nifty",
    "bank nifty": "The Bank Nifty", "banknifty": "The Bank Nifty", "sensex": "The Sensex",
    "reliance": "Reliance", "tcs": "TCS", "infosys": "Infosys", "hdfc": "HDFC",
    "google": "Google", "googl": "Google", "amazon": "Amazon", "amzn": "Amazon",
    "microsoft": "Microsoft", "msft": "Microsoft", "netflix": "Netflix",
    "natural gas": "Natural gas", "copper": "Copper", "platinum": "Platinum",
    "usd inr": "The dollar-rupee rate", "usdinr": "The dollar-rupee rate",
    "usd/inr": "The dollar-rupee rate", "dow jones": "The Dow Jones", "dow": "The Dow Jones",
}  # fmt: skip
_DEFINES: Final = re.compile(
    r"\bwhat('?s| is| are| does)\b|\bmean(s|ing)?\b|\bexplain\b|\bdefine\b", re.I
)


def symbol_for(market: str, symbols: Sequence[str]) -> str | None:
    """The symbol one of code's own market names stands for."""
    stem = _ALIASES.get(market)
    return next((s for s in symbols if stem and s.upper().startswith(stem)), None)


def code_reply(question: str, symbols: Sequence[str] | None = None) -> tuple[str, str] | None:
    """``(detail, sentence)`` when code can already tell what to say back.

    A figure with no market ("RSI", "price now") gets "Which market?", and his
    next word is joined to it as a follow-up. A market the app does not have
    gets the list of those it does, not his account balance.
    """
    known = list(dict.fromkeys(_ALIASES.values())) if symbols is None else symbols
    if not known or _instruments_named(question, known) or parse_what_if(question) is not None:
        return None
    lowered = question.lower()
    away = next((w for w in sorted(_ELSEWHERE, key=len, reverse=True) if _has(w, lowered)), None)
    if away is not None:
        left = _without_names(question, [w for w in _ELSEWHERE if _has(w, lowered)])
        bare = not re.search(r"[A-Za-z0-9]", _FILLER.sub(" ", left))
        if bare or _figures(left, []) is not None:
            return (
                "market_not_here",
                f"{_ELSEWHERE[away]} isn't one of the markets here. "
                f"I can tell you about {_MARKETS_LIST}.",
            )
        return None
    if read_overview(question) is not None or (terms_in(question) and _DEFINES.search(question)):
        return None
    if _figures(question, []) is not None:
        return "which_market", WHICH_MARKET
    return None


def unread(question: str, symbols: Sequence[str]) -> bool:
    """No word in the question told the router what it is about."""
    return route(question, symbols) == [
        ("how_fortitude_works", None),
        ("account_summary", None),
        ("positions", None),
    ] and not (_ACCOUNT.search(question) or _POSITIONS.search(question))


# --- the tools ---------------------------------------------------------------


async def _how_it_works(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    for label, value in PRODUCT.values():
        pack.add("how_fortitude_works", label, value)


async def _glossary(env: KisaEnv, pack: FactPack, term: str | None) -> None:
    if term and term in GLOSSARY:
        pack.add("glossary", f"Meaning of {term}", GLOSSARY[term][1])


async def _account(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    a = await env.reads.account(env.user_id)
    t = "account_summary"
    pack.add(t, "Starting balance", _rs(a.starting_paise), href="/home")
    pack.add(t, "Balance (closed trades)", _rs(a.balance_paise))
    pack.add(t, "Unrealised profit or loss on open positions", _rs(a.unrealised_paise))
    pack.add(t, "Equity (balance plus open profit or loss)", _rs(a.equity_paise))
    pack.add(t, "Margin locked in open positions", _rs(a.locked_margin_paise))
    pack.add(t, "Free to use", _rs(a.free_paise))
    pack.add(t, "Open positions", str(a.open_positions), href="/positions")


async def _how_to(env: KisaEnv, pack: FactPack, topic: str | None) -> None:
    if topic and topic in HOW_TO:
        label, value, href = HOW_TO[topic]
        pack.add("how_to", label, value, href=href)


def _loss_at_stop(paise: int | None) -> str:
    if paise is None:
        return "not known"
    if paise < 0:
        return f"none: the stop locks in a gain of {_rs(-paise)}"
    return _rs(paise)


def _distance_to_stop(paise: int | None) -> str:
    if paise is None:
        return "not known"
    if paise < 0:
        return "none: the price is already past the stop"
    return _rs(paise)


async def _positions(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    t = "positions"
    every = await env.reads.positions(env.user_id)
    rows = [p for p in every if symbol is None or p.symbol == symbol]
    if symbol is not None and not rows:
        name = await _display_name(env, symbol)
        pack.add(t, f"Open position in {name}", "none", href="/positions")
    elif not every:
        pack.add(t, "Open positions", "none", href="/positions")
        return
    if every:
        # Account-wide totals, from the engine's own functions: the model never adds (rule 3).
        total = at_risk_if_all_stops_hit_paise(p.loss_at_stop_paise for p in every)
        pack.add(t, "Loss if every open stop is hit, fees included", _rs(total), href="/positions")
        try:
            account = await env.reads.account(env.user_id)
            pack.add(t, "Margin locked across open positions", _rs(account.locked_margin_paise))
        except Exception as error:
            log.warning(
                "kisa.tool_failed", tool="positions.account", error_type=type(error).__name__
            )
    compact = len(rows) > 2
    for p in rows[:5]:
        name = p.display_name
        pack.add(
            t,
            f"{name} position",
            f"{_side(p.side)}, {p.contracts} contracts at an average {_usd(p.average_entry)}, "
            f"opened {format_ist(p.opened_at)}",
            href="/positions",
        )
        pack.add(t, f"{name} unrealised profit or loss", _rs(p.unrealised_paise))
        stop = _usd(p.stop_price) if p.protected else f"{_usd(p.stop_price)} (not protected yet)"
        pack.add(t, f"{name} stop price", stop)
        pack.add(
            t, f"{name} loss if the stop is hit, fees included", _loss_at_stop(p.loss_at_stop_paise)
        )
        if compact:
            continue
        pack.add(
            t,
            f"{name} rupees the price can move before the stop",
            _distance_to_stop(p.distance_to_stop_paise),
        )
        if p.target_price is not None:
            pack.add(t, f"{name} target price", _usd(p.target_price))
        pack.add(t, f"{name} forced-close price", _usd(p.liquidation_price))
        pack.add(t, f"{name} margin locked", _rs(p.margin_paise))
        lev = "not set" if p.leverage is None else f"{p.leverage.normalize():f}x"
        pack.add(t, f"{name} leverage", f"{lev}, {p.margin_mode} margin")


async def _orders(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    t = "why_logs"
    rows = await env.reads.orders(env.user_id, 6)
    if not rows:
        pack.add(t, "Recent orders", "none")
        return
    for o in rows[:6]:
        reason = f" ({o.state_reason})" if o.state_reason else ""
        pack.add(
            t,
            f"{o.display_name} {o.role} order {o.client_order_id}",
            f"{_side(o.side)} {o.size_contracts} contracts, {o.filled_contracts} filled, "
            f"{o.state}{reason}, placed {format_ist(o.created_at)}",
            href=f"/orders/{o.client_order_id}/why",
        )


async def _limits(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    t = "limits"
    body = await env.limits()
    if not body:
        return
    for item in body.get("account_limits", [])[:8]:
        value = _rs(item["paise"]) if "paise" in item else str(item.get("value", ""))
        note = str(item.get("note") or "").strip()
        pack.add(t, str(item["label"]), f"{value}{f' ({note})' if note else ''}", href="/limits")
    for guard in body.get("guards", [])[:3]:
        state = "on now" if guard.get("state") == "active" else "ready"
        pack.add(t, str(guard.get("name")), f"{state}. {guard.get('description', '')}".strip())
    if body.get("paused_banner"):
        pack.add(t, "Trading paused", str(body["paused_banner"].get("reason", "yes")))


#: Rule 11's own line: a price older than this blocks new entries, so it is not "live".
_LIVE_PRICE_SECONDS: Final = 30


def _age(seconds: int) -> str:
    for size, word in ((86_400, "day"), (3_600, "hour"), (60, "minute")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {word}{'' if n == 1 else 's'} old"
    return f"{seconds} seconds old"


async def _instrument(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    t = "instrument_facts"
    rows = await _instruments(env)
    v = next((r for r in rows if r.symbol == symbol), None)
    if v is None:
        return
    name = v.display_name
    href = f"/trade/chart/{v.symbol}"
    # Rupees first (rule 1): the engine's own rupee figure, the dollar price beside it.
    unit = getattr(v, "unit", "unit") or "unit"
    mark_paise = getattr(v, "mark_paise", None)
    # To the cent: the feed's mark can carry eight decimals, which nobody reads.
    cents = Decimal("0.01")
    mark = _usd(None if v.mark is None else v.mark.quantize(cents, rounding=ROUND_HALF_UP))
    if mark_paise is not None:
        pack.add(t, f"{name} mark price", f"{_rs(mark_paise)} per {unit} ({mark})", href=href)
    else:
        pack.add(t, f"{name} mark price", mark, href=href)
    if v.mark_age_seconds is not None:
        pack.add(t, f"{name} price age", f"{v.mark_age_seconds} seconds")
        if v.mark_age_seconds > _LIVE_PRICE_SECONDS:
            pack.add(t, f"{name} price is not live", f"the last one is {_age(v.mark_age_seconds)}")
    pack.add(t, f"{name} market", "open" if v.market_open else "closed")
    if not v.market_open and v.next_open_utc is not None:
        pack.add(t, f"{name} next opens", f"{format_ist(v.next_open_utc)}")
    pack.add(t, f"{name} one contract is worth", f"{format(v.contract_value.normalize(), 'f')}")
    pack.add(t, f"{name} taker fee rate", f"{(v.taker_fee_rate * 100).normalize():f}%")
    if v.funding_rate is not None:
        pack.add(
            t,
            f"{name} funding rate",
            f"{(v.funding_rate * 100).normalize():f}% every {v.funding_interval_hours} hours",
        )
    pack.add(t, f"{name} highest leverage here", "5x")


def _to_paise(usd: Decimal, rate: Decimal | None) -> int | None:
    """Dollars to paise at the engine's own rate (its rupee mark over its dollar mark)."""
    if rate is None:
        return None
    return int((usd * rate).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _rupees_and_dollars(usd: Decimal, rate: Decimal | None, unit: str) -> str:
    paise = _to_paise(usd, rate)
    if paise is None:
        return _usd(usd)
    return f"{_rs(paise)} per {unit} ({_usd(usd)})"


def _price_line(usd: Decimal, rate: Decimal | None, unit: str) -> str:
    """An indicator's own price, to the cent. MACD can be below zero."""
    cents = usd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line = _rupees_and_dollars(abs(cents), rate, unit)
    return re.sub(r"[₹$]", lambda m: f"-{m.group(0)}", line) if cents < 0 else line


def _indicator_value(
    indicator: Indicator, values: list[Decimal], rate: Decimal | None, unit: str
) -> str:
    if indicator.kind == "rsi":
        return f"{values[0].quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}"
    lines = [_price_line(v, rate, unit) for v in values]
    if indicator.kind == "macd":
        return f"{lines[0]}, with its signal line at {lines[1]},"
    if indicator.kind == "bollinger":
        return f"{lines[0]} for the upper band, {lines[1]} middle and {lines[2]} lower"
    return lines[0]


async def _indicators(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    """RSI, MACD, moving averages, Bollinger, VWAP and ATR now, as the chart has them (D7).

    :mod:`fortitude_api.kisa.readings` picks and computes them from the chart's
    own bars; prices are in rupees first at the engine's rate (rule 1, rule 3).
    """
    t = "indicators"
    v = next((r for r in await _instruments(env) if r.symbol == symbol), None)
    if v is None or symbol is None:
        return
    asked = parse_indicators(_without_names(env.question, list(_ALIASES)))
    needed = candles_needed(asked)
    intervals = list(dict.fromkeys(interval for _, interval in needed))
    results = await asyncio.gather(
        *(env.reads.candles(env.user_id, symbol, i, RANGE_FOR[i]) for i in intervals)
    )
    bars = {i: tuple(getattr(r, "candles", ())) for i, r in zip(intervals, results, strict=True)}
    unit = getattr(v, "unit", "unit") or "unit"
    mark_paise = getattr(v, "mark_paise", None)
    rate = None if mark_paise is None or not v.mark else Decimal(mark_paise) / v.mark
    href = f"/trade/chart/{v.symbol}"
    for indicator, interval in needed:
        candles = "today since 05:30 IST" if indicator.kind == "vwap" else TIMEFRAMES[interval][0]
        label = f"{v.display_name} {indicator.label}, {candles}"
        on = candles if indicator.kind == "vwap" else f"on {candles}"
        if not indicator.length_ok:
            pack.add(t, label, f"not available: a length is from 2 to {MAX_PERIOD}", href=href)
            continue
        values = latest(indicator, bars[interval], now=env.now)
        if values is None:
            pack.add(t, label, f"not available {on}: too little price history", href=href)
            continue
        value = f"{_indicator_value(indicator, values, rate, unit)} {on}"
        if is_old(bars[interval], interval, now=env.now):
            value += f" (the latest candle is from {format_ist(bars[interval][-1].ts)})"
        pack.add(t, label, value, href=href)
    if asked.longer_than_daily:
        pack.add(
            t,
            f"{v.display_name} weekly and monthly readings, longer candles",
            "not available: daily candles are the longest here",
        )


def _move_value(move: Since, rate: Decimal | None, unit: str) -> str:
    if move.change == 0:
        return "unchanged"
    word = "up" if move.change > 0 else "down"
    pct = "" if move.pct is None else f", {move.pct}%"
    return f"{word} {_rupees_and_dollars(abs(move.change), rate, unit)}{pct}"


async def _market_move(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    """How it moved today, over 24 hours and 7 days, and on a typical day.

    From the stored candles; :mod:`fortitude_api.kisa.moves` does the sums in
    Decimal, and rupees are at the engine's own rate (rule 1, rule 3).
    """
    t = "market_move"
    rows = await _instruments(env)
    v = next((r for r in rows if r.symbol == symbol), None)
    if v is None or symbol is None:
        return
    name = v.display_name
    href = f"/trade/chart/{v.symbol}"
    day_start, _ = trading_day_bounds(env.now)
    intraday, daily = await asyncio.gather(
        env.reads.candles(env.user_id, symbol, "15m", "5d"),
        env.reads.candles(env.user_id, symbol, "1d", "3mo"),
    )
    m = moves_from(
        tuple(getattr(intraday, "candles", ())),
        tuple(getattr(daily, "candles", ())),
        now=env.now,
        day_start=day_start,
    )
    unit = getattr(v, "unit", "unit") or "unit"
    mark_paise = getattr(v, "mark_paise", None)
    rate = None if mark_paise is None or not v.mark else Decimal(mark_paise) / v.mark
    if m.today is None:
        pack.add(t, f"{name} move today", "no prices stored yet today", href=href)
    else:
        # The first stored bar today may start after 05:30 IST (a US-session
        # instrument's first bar is at the US open): say the time it really starts.
        since = f"{to_ist(m.today.start_ts):%H:%M} IST"
        pack.add(t, f"{name} move since {since}", _move_value(m.today, rate, unit), href=href)
        pack.add(t, f"{name} price at {since}", _rupees_and_dollars(m.today.start, rate, unit))
        pack.add(
            t, f"{name} latest price in the candles", _rupees_and_dollars(m.today.end, rate, unit)
        )
        if m.high is not None and m.low is not None:
            pack.add(t, f"{name} high today", _rupees_and_dollars(m.high, rate, unit))
            pack.add(t, f"{name} low today", _rupees_and_dollars(m.low, rate, unit))
    if m.day_24h is not None:
        pack.add(t, f"{name} move over the last 24 hours", _move_value(m.day_24h, rate, unit))
    if m.week is not None:
        pack.add(t, f"{name} move over the last 7 days", _move_value(m.week, rate, unit))
    if m.typical_daily_pct is not None and m.typical_days >= 5:
        last = m.today.end if m.today is not None else None
        rupees = ""
        if last is not None and rate is not None:
            usd = (last * m.typical_daily_pct / 100).quantize(Decimal("0.01"))
            rupees = f", about {_rupees_and_dollars(usd, rate, unit)} at the latest price"
        pack.add(
            t,
            f"{name} typical daily move (spread of daily changes, last {m.typical_days} days)",
            f"{m.typical_daily_pct}%{rupees}",
        )
    elif m.typical_days < 5:
        pack.add(t, f"{name} typical daily move", "not enough daily history stored yet")


#: Candle reads at once: each takes its own connection, and the pool is small.
_OVERVIEW_READS: Final = 3


async def _market_overview(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    """Every market's price and move today, the biggest moves, the next event, headlines.

    One fact is one market's whole line, so the sentence Kisa shows is the fact
    itself. Moves are the same figure "how much did gold move today" gives.
    """
    t = "market_overview"
    day_start, _end = trading_day_bounds(env.now)
    slots = asyncio.Semaphore(_OVERVIEW_READS)

    async def today(symbol: str) -> Since | None:
        try:
            async with slots:
                bars = await env.reads.candles(env.user_id, symbol, "15m", "5d")
        except Exception as error:  # one market's gap must not lose the other seven
            log.warning("kisa.tool_failed", tool=f"{t}.candles", error_type=type(error).__name__)
            return None
        candles = tuple(getattr(bars, "candles", ()))
        return moves_from(candles, (), now=env.now, day_start=day_start).today

    stems = list(dict.fromkeys(_ALIASES.values()))  # gold first, as everywhere in the app
    rows = sorted(
        await _instruments(env),
        key=lambda r: next((i for i, s in enumerate(stems) if r.symbol.startswith(s)), len(stems)),
    )
    # The closed ones nearly always reopen together: said once, not on every line.
    opening = {r.next_open_utc for r in rows if not r.market_open}
    together = next(iter(opening)) if len(opening) == 1 else None
    moves = await asyncio.gather(*(today(r.symbol) for r in rows))
    for v, move in zip(rows, moves, strict=True):
        parts = []
        mark_paise = getattr(v, "mark_paise", None)
        if mark_paise is not None:
            parts.append(f"{_rs(mark_paise)} per {getattr(v, 'unit', 'unit') or 'unit'}")
        elif v.mark is not None:
            parts.append(_usd(v.mark.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))
        else:
            parts.append("no price right now")
        if move is not None:
            parts.append(f"{move_words(move)} since {to_ist(move.start_ts):%H:%M} IST")
        else:
            parts.append("no move recorded yet today")
        note = ""
        if not v.market_open:
            apart = v.next_open_utc is not None and together is None
            opens = f", opens {when_ist(v.next_open_utc)}" if apart else ""
            note = f" (closed{opens})"
        elif v.mark_age_seconds is not None and v.mark_age_seconds > _LIVE_PRICE_SECONDS:
            note = f" (not live: this price is {_age(v.mark_age_seconds)})"
        pack.add(t, v.display_name, ", ".join(parts) + note, href=f"/trade/chart/{v.symbol}")
    if not rows:
        return
    moved = [(v.display_name, m) for v, m in zip(rows, moves, strict=True) if m is not None]
    for label, value in biggest(moved).items():
        pack.add(t, label, value)
    if together is not None:
        pack.add(t, REOPEN, when_ist(together))
    body = None if env.calendar is None else await env.calendar(None)
    events = sorted((body or {}).get("events", []), key=lambda e: str(e["starts_at"]))
    # The next one marked high importance, or failing that simply the next one.
    event = next((e for e in events if e.get("importance") == "high"), None) or next(
        iter(events), None
    )
    if event is not None:
        when = when_ist(datetime.fromisoformat(str(event["starts_at"])))
        pack.add(t, NEXT_EVENT, f"{event.get('title', '')}, {when}")
    # Kisa never repeats a headline: she says whether there are any, and where.
    news = await env.headlines(None)
    stored = bool((news or {}).get("rows"))
    pack.add(
        t,
        HEADLINES,
        "the latest are on the News screen" if stored else "none available right now",
        href="/news",
    )


#: The move is shown on this much position when he holds none and names no capital.
_EACH_RUPEES: Final = Decimal(10_000)
#: A bare price is read in the currency it is within this many times of.
_NEAR: Final = Decimal(4)
_MOST_LEVERAGE: Final = Decimal(5)


def _supposed_mark(what: WhatIf, mark: Decimal, rate: Decimal) -> Decimal | None:
    """The dollar price he supposes, or None when the figure he typed is no price of this."""
    if what.pct is not None:
        return mark * (1 + what.pct / 100) if what.pct > -100 else None
    if what.amount is not None:
        price = mark + (what.amount * 100 / rate if what.currency == "inr" else what.amount)
        return price if price > 0 else None
    if what.level is None or what.level <= 0:
        return None
    in_dollars = {"usd": what.level, "inr": what.level * 100 / rate}
    tries = [in_dollars[what.currency]] if what.currency else list(in_dollars.values())
    return next((p for p in tries if mark / _NEAR <= p <= mark * _NEAR), None)


def _up_or_down(paise: int) -> str:
    if paise == 0:
        return "level"
    return f"{'up' if paise > 0 else 'down'} {_rs(abs(paise))}"


async def _what_if(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    """What a move he names would do to his open trade, or to the capital he names.

    Each fact is one whole sentence. The trade's result is the engine's own
    ``price_move_paise``; a stop or target the move would pass is said instead,
    because the trade would already have closed there.
    """
    t = "what_if"
    what = parse_what_if(env.question)
    if what is None:
        return
    rows = await _instruments(env)
    every = await env.reads.positions(env.user_id)
    named = _instruments_named(env.question, [r.symbol for r in rows])
    held = {p.symbol for p in every}
    symbol = named[0] if len(named) == 1 else (next(iter(held)) if len(held) == 1 else None)
    if len(named) > 1 or symbol is None:
        pack.add(t, "Market", "Which market? Ask about one at a time, for example gold.")
        return
    v = next((r for r in rows if r.symbol == symbol), None)
    if v is None:
        return
    name, unit = v.display_name, getattr(v, "unit", "unit") or "unit"
    if not v.mark or not v.mark_paise:
        pack.add(t, f"{name} price", f"There is no {name} price right now to work this out from.")
        return
    rate = Decimal(v.mark_paise) / v.mark  # paise per dollar, the engine's own
    price = _supposed_mark(what, v.mark, rate)
    if price is None:
        pack.add(
            t,
            f"{name} price now",
            f"I can't use that figure as a {name} price. It is at {_rs(v.mark_paise)} per {unit} "
            f"({_price_in_dollars(v.mark)}) now.",
        )
        return
    pct = ((price - v.mark) / v.mark * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    way = "rise" if pct >= 0 else "fall"
    size = f"{abs(pct).normalize():f}%"
    stale = ""
    if v.mark_age_seconds is not None and v.mark_age_seconds > _LIVE_PRICE_SECONDS:
        stale = f" The price it starts from is {_age(v.mark_age_seconds)}."
    pack.add(
        t,
        f"{name} after a {size} {way}",
        f"A {size} {way} would put {name} at {_price_line(price, rate, unit)}.{stale}",
        href=f"/trade/chart/{symbol}",
    )
    # "If I short gold" while he holds a buy is about a trade he does not have.
    his = [p for p in every if p.symbol == symbol and (not what.short or p.side == "short")]
    if what.capital_rupees is None and his:
        for p in his:
            _what_if_held(pack, p, v, price, rate, unit)
        return
    leverage = what.leverage or Decimal(1)
    # Said in the same sentence, so an answer never needs more than the four it may have.
    capped = "Leverage here goes up to 5x, so I used 5x. " if leverage > _MOST_LEVERAGE else ""
    leverage = min(leverage, _MOST_LEVERAGE)
    capital = what.capital_rupees
    exposure = _EACH_RUPEES if capital is None else capital * leverage
    good = (way == "fall") == what.short
    result = "gain" if good else "loss"
    # Part of a paisa counts against him: a loss rounds up, a gain down.
    against = ROUND_FLOOR if good else ROUND_CEILING
    moved = int((exposure * abs(pct)).to_integral_value(rounding=against))
    if capital is None:
        pack.add(
            t,
            f"{name} trade",
            f"You have no open {name} {'short' if what.short else 'trade'}. "
            f"On each {_rs(int(exposure * 100))} of {name} "
            f"{'sold short' if what.short else 'bought'}, that is a {result} of {_rs(moved)} "
            "before fees.",
        )
    else:
        pack.add(
            t,
            f"{_rs(int(capital * 100))} at {leverage.normalize():f}x",
            f"{capped}{_rs(int(capital * 100))} at {leverage.normalize():f}x is "
            f"{_rs(int(exposure * 100))} "
            f"of {name}. {'Sold short' if what.short else 'Bought'}, that is a {result} of "
            f"{_rs(moved)} before fees.",
        )
        if not good and moved >= int(capital * 100):
            pack.add(
                t,
                "Forced close",
                "That is all of the capital behind it, so it would be closed by force before then.",
            )
    if not good:
        pack.add(
            t,
            "The stop",
            "Every trade here has a stop, which closes it sooner if the price gets there first.",
            href="/limits",
        )


def _price_in_dollars(usd: Decimal) -> str:
    return _usd(usd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _what_if_held(pack: FactPack, p: Any, v: Any, price: Decimal, rate: Decimal, unit: str) -> None:
    t = "what_if"
    name, long = p.display_name, p.side == "long"
    trade = f"Your {name} {_side(p.side)} trade"

    def passed(level: Decimal | None, *, below: bool) -> bool:
        return level is not None and (price <= level if below else price >= level)

    if p.protected and passed(p.stop_price, below=long):
        result = p.loss_at_stop_paise
        ends = (
            ""
            if result is None
            else (
                f", for a loss of about {_rs(result)} with fees"
                if result >= 0
                else f", for a gain of about {_rs(-result)} after fees"
            )
        )
        pack.add(
            t,
            f"{name} stop",
            f"{trade} would not get that far: its stop at {_price_line(p.stop_price, rate, unit)} "
            f"comes first and would close it{ends}.",
            href="/positions",
        )
        pack.add(
            t,
            "A fast market",
            "If the price jumps past the stop, it closes at the next price available, so the "
            "result can be worse.",
        )
        return
    if passed(p.target_price, below=not long):
        gain = getattr(p, "gain_at_target_paise", None)
        ends = "" if gain is None else f", for a gain of about {_rs(gain)} after fees"
        pack.add(
            t,
            f"{name} target",
            f"{trade} would not get that far: its target at "
            f"{_price_line(p.target_price, rate, unit)} comes first and would close it{ends}.",
            href="/positions",
        )
        return
    if passed(p.liquidation_price, below=long):
        pack.add(
            t,
            f"{name} forced close",
            f"{trade} would not get that far: it would be closed by force at about "
            f"{_price_line(p.liquidation_price, rate, unit)}. Its stop is not in place yet.",
            href="/positions",
        )
        return
    result = price_move_paise(
        side=p.side,
        contracts=p.contracts,
        entry=p.average_entry,
        mark=price,
        contract_value=v.contract_value,
        fx_rate=rate / 100,
    )
    pack.add(
        t,
        f"{name} trade at that price",
        f"{trade} would be {_up_or_down(int(result))} on the price since you opened it, "
        "before fees.",
        href="/positions",
    )
    if p.protected and p.stop_price is not None:
        pack.add(
            t,
            f"{name} stop",
            f"Its stop at {_price_line(p.stop_price, rate, unit)} would not be reached.",
            href="/positions",
        )
    elif not p.protected:
        pack.add(t, f"{name} stop", "Its stop is not in place yet.", href="/positions")


async def _market_hours(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    """The US session's regular hours on today's date, in IST, from ``market_hours``."""
    t = "market_hours"
    day = env.now.astimezone(EXCHANGE_TZ).date()
    opens = datetime.combine(day, REGULAR_OPEN, tzinfo=EXCHANGE_TZ)
    closes = datetime.combine(day, REGULAR_CLOSE, tzinfo=EXCHANGE_TZ)
    pack.add(
        t,
        "US market regular hours",
        f"Monday to Friday, {REGULAR_OPEN:%H:%M} to {REGULAR_CLOSE:%H:%M} New York time, "
        f"which is {to_ist(opens):%H:%M} to {to_ist(closes):%H:%M} IST at this time of "
        "year. Shut on US market holidays, and some days close early.",
    )
    pack.add(
        t,
        "What follows the US session here",
        "Silver, oil, the Nasdaq 100, the S&P 500, Nvidia, Tesla and Apple. Gold trades "
        "around the clock on weekdays.",
    )
    if env.calendar is None:
        return
    body = await env.calendar(None)
    market = (body or {}).get("us_market") or {}
    if not market:
        return
    if market.get("open"):
        pack.add(t, "US market now", "open")
        if market.get("next_close_at"):
            closes_at = datetime.fromisoformat(str(market["next_close_at"]))
            pack.add(t, "US market closes", format_ist(closes_at))
    else:
        pack.add(t, "US market now", "closed")
        if market.get("next_open_at"):
            opens_at = datetime.fromisoformat(str(market["next_open_at"]))
            pack.add(t, "US market next opens", format_ist(opens_at))


async def _calendar(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    """The curated calendar's events for the next seven days (the owner's weekly import)."""
    t = "calendar"
    if env.calendar is None:
        return
    body = await env.calendar(symbol)
    if body is None:
        return
    events = list(body.get("events", []))
    if not events:
        pack.add(t, "Calendar events in the next seven days", "none listed", href="/news")
        return
    for event in events[:6]:
        when = format_ist(datetime.fromisoformat(str(event["starts_at"])))
        pack.add(
            t,
            f"{event.get('kind', 'Calendar')} event",
            f"{event.get('title', '')}, {when}, {event.get('importance', 'medium')} importance",
            href="/news",
        )


def _signed(paise: int) -> str:
    if paise > 0:
        return f"+{_rs(paise)}"
    if paise < 0:
        return f"-{_rs(-paise)}"
    return _rs(0)


_CLOSED_WHY: Final = {
    "manual": "you closed it",
    "stop_button": "you closed everything at once from STOP",
    "stop": "its stop was hit",
    "target": "it reached its target",
    "strategy": "the exit rule of the strategy that opened it was met",
    "forced": "it was closed by force when the margin behind it ran out",
}


async def _history(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    """Today, this week and all time, from closed trades. Code adds; the model never does."""
    t = "history"
    if env.closed is None:
        return
    rows = list(await env.closed(None))
    names = {r.symbol: r.display_name for r in await _instruments(env)}

    def name(trade: Any) -> str:
        return str(names.get(getattr(trade, "symbol", ""), trade.instrument))

    if symbol is not None:
        rows = [r for r in rows if getattr(r, "symbol", "") == symbol]
    scope = f" in {names.get(symbol, 'that instrument')}" if symbol else ""
    if not [r for r in rows if r.exit_reason != "reset"]:
        pack.add(t, f"Closed trades{scope}", "none yet", href="/positions")
        return
    day, _ = trading_day_bounds(env.now)
    periods = (
        ("today (since 05:30 IST)", day),
        ("this week (since Monday 05:30 IST)", week_start(env.now)),
        ("all time", None),
    )
    for label, since in periods:
        rec = record_of([r for r in rows if since is None or r.closed_at >= since], name)
        pack.add(
            t,
            f"Result{scope} {label}, after fees",
            f"{_signed(rec.result_paise)} from {rec.trades} closed trades",
            href="/positions",
        )
    rec = record_of(rows, name)
    if rec.win_rate_pct is not None:
        pack.add(
            t,
            f"Win rate{scope}, all time",
            f"{rec.win_rate_pct}% ({rec.wins} won, {rec.losses} lost, of {rec.trades})",
        )
    pack.add(t, f"Fees paid{scope}, all time, GST included", _rs(rec.fees_paise))
    pack.add(t, f"Funding{scope}, all time (positive is paid)", _signed(rec.funding_paise))
    if not symbol:
        if rec.best is not None:
            pack.add(
                t,
                "Instrument that made the most, all time",
                f"{rec.best[0]}, {_signed(rec.best[1])}",
            )
        if rec.worst is not None:
            pack.add(
                t,
                "Instrument that lost the most, all time",
                f"{rec.worst[0]}, {_signed(rec.worst[1])}",
            )
    for which, trade in (("Biggest win", rec.biggest_win), ("Biggest loss", rec.biggest_loss)):
        if trade is not None:
            pack.add(
                t,
                f"{which}{scope}",
                f"{name(trade)}, {_signed(int(trade.net_paise))}, "
                f"closed {format_ist(trade.closed_at)}",
                href=f"/orders/{trade.order_id}/why",
            )
    for trade in [r for r in rows if r.exit_reason != "reset"][:3]:
        why = _CLOSED_WHY.get(trade.exit_reason or "", "it was closed")
        pack.add(
            t,
            f"Recent close: {name(trade)} {trade.direction}",
            f"{_signed(int(trade.net_paise))}, closed {format_ist(trade.closed_at)} because {why}",
            href=f"/orders/{trade.order_id}/why",
        )


_REJECTED_STATES: Final = frozenset({"rejected", "cancelled", "blocked", "expired"})


async def _refusal_why(env: KisaEnv, pack: FactPack, _: str | None) -> None:
    """Why his latest refused order was refused: the why page's own code-written lines."""
    t = "refusal_why"
    orders = await env.reads.orders(env.user_id, 10)
    hit = next((o for o in orders if str(o.state) in _REJECTED_STATES), None)
    if hit is None:
        pack.add(
            t,
            "Refused orders among your last ten",
            "none. A trade the checks block before it is placed is explained on its trade "
            "card at the time, and is not an order.",
            href="/activity",
        )
        return
    href = f"/orders/{hit.client_order_id}/why"
    reason = f" ({hit.state_reason})" if hit.state_reason else ""
    pack.add(
        t,
        f"Latest refused order: {hit.display_name} {hit.role}",
        f"{hit.state}{reason}, placed {format_ist(hit.created_at)}",
        href=href,
    )
    if env.order_why is None:
        return
    trace = await env.order_why(hit.client_order_id)
    for section in (trace or {}).get("sections", []):
        for line in section.get("lines", [])[:6]:
            text = str(line)
            if "blocked" in text.lower() or "refused" in text.lower() or "rejected" in text.lower():
                pack.add(
                    t, f"Why it was refused ({section.get('title', 'record')})", text, href=href
                )


async def _headlines(env: KisaEnv, pack: FactPack, symbol: str | None) -> None:
    t = "headlines"
    body = await env.headlines([symbol] if symbol else None)
    if not body:
        return
    rows = list(body.get("rows", []))[:5]
    if not rows:
        pack.add(t, "Stored headlines", "none in the last few days", href="/news")
        return
    for row in rows:
        published = row.get("published") or {}
        when = str(published.get("as_of") or published.get("value") or "")
        pack.add(
            t,
            f"Headline from {row.get('domain', 'a news site')} ({when[:16].replace('T', ' ')} UTC)",
            str(row.get("title", ""))[:200],
            href=f"/news/{row.get('instrument')}" if row.get("instrument") else "/news",
            untrusted=True,
        )


_RUN: Final[dict[str, Callable[[KisaEnv, FactPack, str | None], Awaitable[None]]]] = {
    "how_fortitude_works": _how_it_works,
    "how_to": _how_to,
    "glossary": _glossary,
    "account_summary": _account,
    "positions": _positions,
    "why_logs": _orders,
    "limits": _limits,
    "instrument_facts": _instrument,
    "indicators": _indicators,
    "market_move": _market_move,
    "market_overview": _market_overview,
    "market_hours": _market_hours,
    "calendar": _calendar,
    "history": _history,
    "refusal_why": _refusal_why,
    "headlines": _headlines,
    "what_if": _what_if,
}


async def gather(
    env: KisaEnv, question: str, plan: list[tuple[str, str | None]] | None = None
) -> FactPack:
    """Run the routed tools, or ``plan`` when the topic reader chose one from its fixed list.

    A tool that fails adds nothing; it never invents a value.
    """
    try:
        symbols = [r.symbol for r in await _instruments(env)]
    except Exception as error:
        log.warning("kisa.tool_failed", tool="instruments", error_type=type(error).__name__)
        symbols = []
    plan = route(question, symbols) if plan is None else plan
    env.question = question

    async def run(name: str, arg: str | None) -> tuple[FactPack, BaseException | None]:
        own = FactPack()
        try:
            await _RUN[name](env, own, arg)
        except Exception as error:
            return own, error
        return own, None

    # Reads through the trading port each take their own connection, so they
    # run at the same time. Reads through his transaction share one
    # connection, which takes one statement at a time: they run one after
    # another, in their own lane, beside the others.
    async def lane(steps: list[int]) -> list[tuple[int, FactPack, BaseException | None]]:
        out = []
        for i in steps:
            own, failed = await run(*plan[i])
            out.append((i, own, failed))
        return out

    tx_steps = [i for i, (name, _) in enumerate(plan) if name in _TX_TOOLS]
    free = [i for i, (name, _) in enumerate(plan) if name not in _TX_TOOLS]
    done: dict[int, tuple[FactPack, BaseException | None]] = {}
    for results in await asyncio.gather(lane(tx_steps), *(lane([i]) for i in free)):
        for i, own, failed in results:
            done[i] = (own, failed)

    # Merged in the plan's order, so the ids and the cap's priority never depend
    # on which read came back first.
    pack = FactPack()
    for i, (name, _) in enumerate(plan):
        own, failure = done[i]
        if failure is not None:
            code = getattr(failure, "code", None)
            log.warning("kisa.tool_failed", tool=name, error_type=type(failure).__name__, code=code)
            message = getattr(failure, "message", None)
            if isinstance(message, str) and message and isinstance(code, str):
                # A refusal from the trading service is a code-written sentence
                # ("you have no paper account yet"): that is itself the fact.
                pack.add(name, "Not available", message)
                pack.tools_used.append(name)
            continue
        for f in own.facts:
            pack.add(f.tool, f.label, f.value, href=f.href, untrusted=f.untrusted)
        for tool, n in own.dropped.items():
            pack.dropped[tool] = pack.dropped.get(tool, 0) + n
        if name not in pack.tools_used:
            pack.tools_used.append(name)
    if pack.dropped:
        # Counts and tool names only: never the question or a value.
        log.info("kisa.facts_truncated", dropped=dict(pack.dropped), kept=len(pack.facts))
    return pack
