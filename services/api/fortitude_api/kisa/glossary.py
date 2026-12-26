"""What Kisa knows without looking anything up: the glossary and how Fortitude works.

Written by us, not by a model, and kept short: each entry is one plain
definition a trader can act on. Delta is never named (rule 9).
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["GLOSSARY", "HOW_TO", "PRODUCT", "how_to_in", "terms_in"]

#: term -> (the words that name it in a question, the definition)
GLOSSARY: Final[dict[str, tuple[tuple[str, ...], str]]] = {
    "stop": (
        ("stop loss", "stop-loss", "stop price", "stop"),
        "The price at which a losing trade is closed for you. Every trade here has one, "
        "and it triggers on the mark price.",
    ),
    "target": (
        ("target", "take profit", "take-profit"),
        "The price at which a winning trade is closed for you. It is optional.",
    ),
    "mark price": (
        ("mark price", "mark"),
        "A fair price for the contract worked out from the market, not the last trade. "
        "Stops and forced closes use it, so one odd trade cannot trigger them.",
    ),
    "leverage": (
        ("leverage", "levered"),
        "How many times your margin the position is worth. It is set on every order "
        "and never goes above 5x here. Higher leverage moves the forced close nearer.",
    ),
    "margin": (
        ("margin",),
        "The rupees set aside to hold a position open. It comes back when the position closes.",
    ),
    "isolated margin": (
        ("isolated",),
        "Only the margin put on this one position backs it. The default here.",
    ),
    "cross margin": (
        ("cross margin", "cross"),
        "Your free balance also backs the position, so its forced close sits further away. "
        "Your stop and the most you can lose do not change.",
    ),
    "forced close": (
        ("forced close", "liquidation", "liquidated", "liquidate"),
        "The price at which the venue would close a position because its margin has run "
        "out. Your stop is always set to come first.",
    ),
    "funding": (
        ("funding",),
        "A small payment between buyers and sellers of a perpetual, every few hours, that "
        "keeps its price near the underlying. It can be paid or received.",
    ),
    "perpetual": (
        ("perpetual", "perp", "perps"),
        "A contract that tracks a price and never expires. You can hold it as long as you "
        "keep the margin.",
    ),
    "contract": (
        ("contract", "contracts", "lot"),
        "One unit of a perpetual. Each instrument says how much of the underlying one "
        "contract is worth.",
    ),
    "paper trading": (
        ("paper", "virtual", "real money"),
        "Trading with virtual rupees against live prices. Nothing here is real money "
        "and no broker account is involved.",
    ),
    "most you can lose": (
        ("most you can lose", "rupees at risk", "risk per trade", "at risk"),
        "What you lose if the stop is hit, fees included. Every trade is sized from it.",
    ),
    "slippage": (
        ("slippage",),
        "The gap between the price you saw and the price you got, because the order book "
        "moved or was thin.",
    ),
    "fees": (
        ("fee", "fees", "gst"),
        "What each fill costs, at the venue's real rates with GST on top. Paper fills "
        "charge them too.",
    ),
    "unrealised": (
        ("unrealised", "unrealized", "open p&l", "open pnl"),
        "The profit or loss on a position that is still open, at the current mark price.",
    ),
    "realised": (
        ("realised", "realized"),
        "Profit or loss that is booked because the position, or part of it, closed.",
    ),
    "reduce-only": (
        ("reduce-only", "reduce only"),
        "An order that can only shrink a position, never grow or flip it. Stops and "
        "closes are reduce-only.",
    ),
    "amber value": (
        ("amber",),
        "A value Kisa or the reader filled in for you. It stays amber until you confirm it.",
    ),
    "backtest": (
        ("backtest", "back test", "back-test"),
        "Running a rule over past prices to see how it would have traded, fees and stops "
        "included. Past results do not promise future ones.",
    ),
    "cooldown": (
        ("cooldown", "cool-down", "cool down"),
        "A pause on new entries in an instrument right after a stop-out, so a loss is not chased.",
    ),
    "mandate": (
        ("mandate",),
        "What you will sign for the event agent: which events and instruments it may propose "
        "trades for, and its limits. The agent is coming soon and cannot be switched on yet.",
    ),
    # Indicators: what each one measures, never what to do about it.
    "RSI": (
        ("rsi", "relative strength index", "relative strength", "overbought", "oversold"),
        "Relative strength index: how much of the recent movement was up rather than down, "
        "from 0 to 100. By convention, above 70 is called overbought and below 30 oversold. "
        "It describes past prices and does not say what comes next. Name a market, such as "
        "gold RSI, to see its reading.",
    ),
    "MACD": (
        ("macd",),
        "The gap between a faster and a slower moving average of the price, beside a "
        "smoothed copy of itself called the signal line. It describes past prices.",
    ),
    "moving average": (
        ("exponential moving average", "moving averages", "moving average", "sma", "ema"),
        "The average closing price over the last so many candles. An exponential one gives "
        "recent candles more weight.",
    ),
    "Bollinger Bands": (
        ("bollinger bands", "bollinger"),
        "A moving average with a line above and below it, set further apart when the price "
        "has been swinging more.",
    ),
    "VWAP": (
        ("vwap",),
        "The average price paid today, weighted by how much traded at each price. It starts "
        "again at 05:30 IST each day.",
    ),
    "average true range": (
        ("average true range", "atr"),
        "How far the price usually travels in one candle, gaps included.",
    ),
}

#: How Fortitude works, as facts Kisa may cite. id -> (label, value)
PRODUCT: Final[dict[str, tuple[str, str]]] = {
    "paper": (
        "What Fortitude is",
        "Paper trading with virtual rupees on live prices. No real money, no broker account.",
    ),
    "stops": (
        "Stops",
        "Every trade has a stop on the mark price. If the stop cannot be placed, the entry "
        "is cancelled.",
    ),
    "leverage": ("Highest leverage", "5x, set on every order"),
    "ways": (
        "Ways to trade",
        "The ticket, the chart, plain-words rules and a marketplace strategy. All of them "
        "become one trade card with the same checks and a stop. You confirm each one, unless "
        "you switched a strategy or rule on to place trades for you. The event agent is coming "
        # Matches AGENT_OPEN in apps/web/lib/agent-open.ts: the two change together.
        "soon: it cannot be switched on yet and proposes no trades.",
    ),
    "stop_button": (
        "The STOP button",
        "On every screen. One tap halts everything new; stops and targets stay in place.",
    ),
    "rules": (
        "Plain-words rules",
        "Type a rule, read it back, confirm the amber values, then backtest it and run it "
        "on paper.",
    ),
    "kisa": (
        "What Kisa does",
        "Reads your numbers and explains them. Kisa has no order tool and cannot place, "
        "change or close a trade.",
    ),
}


#: How to do something on Fortitude, as facts Kisa may cite, each with the screen
#: where he does it himself. topic -> (label, value, href). Code-written; Kisa
#: explains where the control is and never works it (rule 3).
HOW_TO: Final[dict[str, tuple[str, str, str | None]]] = {
    "move_stop": (
        "How to move a stop",
        "Open Positions and tap Move stop on the trade, then type the new price. It shows "
        "what the new stop would cost in rupees before it is saved. A stop can be moved "
        "but never removed.",
        "/positions",
    ),
    "close_one": (
        "How to close one position",
        "Open Positions and tap Close on the trade. It shows the rupee result before "
        "anything is closed.",
        "/positions",
    ),
    "close_all": (
        "How to close everything",
        "Open the STOP screen and use Close everything. It shows the rupee result before "
        "anything is closed. The STOP button on its own halts everything new and leaves "
        "stops and targets in place.",
        "/stop",
    ),
    "cancel_entry": (
        "How to cancel an entry that has not filled",
        "Open Positions and tap Cancel entry on the waiting order.",
        "/positions",
    ),
    "reset": (
        "How to reset the practice account",
        "Open Settings and use Start again. It closes your open trades and gives you fresh "
        "practice money, and shows what that comes to before anything happens.",
        "/settings",
    ),
    "sizing": (
        "How the size of a trade is worked out",
        "You choose the most you want to lose and where the stop goes. Code works out how "
        "many contracts fit so that hitting the stop loses no more than that, fees "
        "included, and rounds the size down.",
        "/trade/ticket",
    ),
    "make_rule": (
        "How to make a rule",
        "Open Rules and type the rule in plain words. Read back what it understood, "
        "confirm the amber values, then backtest it and run it on paper.",
        "/rules",
    ),
    "last_price": (
        "Last price and mark price",
        "The last price is the most recent trade. The mark price is a fair price worked out "
        "from the market. Stops and forced closes use the mark, so one odd trade cannot "
        "trigger them.",
        None,
    ),
}

#: A question asking how, or where, he does something himself.
_ASKS_HOW: Final = re.compile(
    r"\b(how|where|steps?|way to|can i|could i|do i|is it possible|what do i do|"
    r"help me|show me)\b",
    re.I,
)
_HOW_TOPICS: Final[tuple[tuple[str, re.Pattern[str], bool], ...]] = (
    # (topic, words, needs a how/where question)
    (
        "move_stop",
        re.compile(
            r"\b(move|moving|change|changing|raise|lower|tighten|widen|adjust|edit|trail)\w*"
            r"\b.{0,24}\bstops?\b|\bstops?\b.{0,12}\b(move|moving|change|changing)\b",
            re.I,
        ),
        True,
    ),
    (
        "close_all",
        re.compile(
            r"\b(close|exit|square off|get out of)\s+(all|everything|every)\b|\bflatten\b",
            re.I,
        ),
        True,
    ),
    ("close_one", re.compile(r"\b(close|exit|square off|get out of)\b", re.I), True),
    ("cancel_entry", re.compile(r"\bcancel\w*\b", re.I), True),
    (
        "reset",
        re.compile(
            r"\b(reset|restart|start (again|over|afresh|fresh)|fresh start|new account|"
            r"top up|more (money|practice money|virtual money))\b",
            re.I,
        ),
        True,
    ),
    (
        "sizing",
        re.compile(
            r"\b(size|sized|sizing|how many contracts|position size|lot size|quantity)\b", re.I
        ),
        False,
    ),
    (
        "make_rule",
        re.compile(r"\b(make|create|write|set up|add|build|new)\b.{0,20}\brules?\b", re.I),
        True,
    ),
    ("last_price", re.compile(r"\b(last price|last traded|ltp)\b", re.I), False),
)


def how_to_in(question: str, *, limit: int = 2) -> list[str]:
    """How-to topics the question asks about. Closing everything beats closing one."""
    asks_how = bool(_ASKS_HOW.search(question))
    found: list[str] = []
    for topic, words, needs_how in _HOW_TOPICS:
        if needs_how and not asks_how:
            continue
        if topic == "close_one" and "close_all" in found:
            continue
        if words.search(question):
            found.append(topic)
        if len(found) >= limit:
            break
    return found


def terms_in(question: str, *, limit: int = 3) -> list[str]:
    """Glossary terms the question names, longest phrase first so 'stop loss' beats 'stop'."""
    q = question.lower()
    found: list[str] = []
    phrases = sorted(
        ((phrase, term) for term, (names, _) in GLOSSARY.items() for phrase in names),
        key=lambda p: -len(p[0]),
    )
    for phrase, term in phrases:
        if term in found:
            continue
        if re.search(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", q):
            found.append(term)
            q = q.replace(phrase, " ")
        if len(found) >= limit:
            break
    return found
