"""'How much would I lose if gold falls 2%?': read by code, worked out by code.

:func:`parse_what_if` reads the move he supposes. The tool (``tools._what_if``)
does the sums with the engine's own functions over his open position, or over
the capital and leverage he typed. No model is asked: it is arithmetic on a move
*he* named, so it says nothing about whether the move will happen.

Reading is narrow on purpose. An order ("buy gold if it falls to 3,900"), a rule
("whenever gold falls 2%"), a question about the past ("when gold fell 2%") and
a request for a view ("should I sell if gold falls 2%?") are not what-ifs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Final, Literal

__all__ = ["WhatIf", "parse_what_if", "without_the_supposing"]

_NUM: Final = r"\d[\d,]*(?:\.\d+)?"
_TIMES: Final = r"(?:\s*(?P<{0}>k|thousand|hazaa?r|lakhs?|lacs?|crores?|cr)\b)?"
_RUPEE: Final = r"(?:₹|rs\.?|inr|rupees?)"
_DOLLAR: Final = r"(?:\$|usd|dollars?)"
_DOWN: Final = (
    r"falls?|fell|falling|drops?|dropped|dropping|go(?:es)? down|went down|is down|down|"
    r"crash(?:es|ed)?|slips?|dips?|declines?|sinks?|tanks?|los(?:es|ing)"
)
_UP: Final = (
    r"rises?|rose|rising|go(?:es)? up|went up|is up|up|gains?|climbs?|jumps?|rall(?:y|ies)|"
    r"increases?"
)
_BY: Final = r"(?:\s+(?:by|another|a further|about|around))*\s+"
_PCT: Final = r"\s*(?:%|percent\b|per cent\b|pc\b)"

#: "falls 2%", "goes up by 5 percent".
_MOVES_PCT: Final = re.compile(rf"\b(?:(?P<d>{_DOWN})|(?:{_UP})){_BY}(?P<n>{_NUM}){_PCT}", re.I)
#: "a 2% fall", and Hindi's order, "2% falls".
_PCT_MOVE: Final = re.compile(
    rf"(?<![\d.,])(?P<n>{_NUM}){_PCT}\s+(?:(?P<d>{_DOWN}|decrease)|(?:{_UP}))\b", re.I
)
#: "falls by ₹1,000", "drops $50", "down 100 points". Points are the dollar quote.
_MOVES_AMOUNT: Final = re.compile(
    rf"\b(?:(?P<d>{_DOWN})|(?:{_UP})){_BY}(?:(?P<r>{_RUPEE})|(?P<u>{_DOLLAR}))?\s*(?P<n>{_NUM})"
    + _TIMES.format("m")
    + rf"(?:\s*(?:(?P<r2>{_RUPEE})|(?P<u2>{_DOLLAR}|points?|pts?)))?(?![\w%]|[,.]\d)",
    re.I,
)
#: "falls to 3900", "hits ₹3,50,000", "goes to $4,100".
_TO_LEVEL: Final = re.compile(
    rf"\b(?:(?:{_DOWN}|{_UP}|goes|go|gets|moves?|comes)\s+(?:back\s+)?to|hits?|reaches|reach|"
    rf"touches|touch|trades at)\s+(?:(?P<r>{_RUPEE})|(?P<u>{_DOLLAR}))?\s*(?P<n>{_NUM})"
    + _TIMES.format("m")
    + rf"(?!{_PCT}|\s*x\b|[\d,.]*\d)(?:\s*(?:(?P<r2>{_RUPEE})|(?P<u2>{_DOLLAR})))?",
    re.I,
)
#: Hindi's order: "4000 reaches".
_LEVEL_REACHED: Final = re.compile(
    rf"(?:(?P<r>{_RUPEE})|(?P<u>{_DOLLAR}))?\s*(?<![\d.,])(?P<n>{_NUM})"
    + _TIMES.format("m")
    + r"\s+(?:(?:(?:pe|par|tak)\s+)?reaches|(?:pe|par|tak)\s+(?:falls|rises|goes|down|up))\b",
    re.I,
)

_IF: Final = re.compile(r"\b(?:if|suppose|supposing|assuming|in case|what happens)\b", re.I)
_OUTCOME: Final = re.compile(
    r"\b(?:what if|what happens|what would|what will|how much|loss|lose|profit|make|gain|"
    r"p&l|pnl|worth|cost)\b",
    re.I,
)
_LOSS_ASK: Final = re.compile(
    r"\bhow much\b.*\b(?:lose|loss|make|gain|profit|cost)\b|\b(?:loss|profit)\b.*\bhow much\b", re.I
)
#: An order, an alert or a rule, not a supposition.
_ORDER: Final = re.compile(
    r"^\W*(?:please |pls |can you |could you )?(?:buy|sell|short|go long|go short|close|exit|"
    r"cancel|place|open|set|alert|notify|remind|tell me (?:if|when)|let me know)\b"
    r"|\b(?:whenever|every time|each time|backtest|"
    r"(?:a|per|each|every) (?:day|week|month|hour))\b",
    re.I,
)
#: The past: "how much did I lose when gold fell 2%", "if I had bought".
_PAST: Final = re.compile(
    r"\b(?:did|was|were|had|yesterday|last (?:week|month|year)|ago|why)\b", re.I
)
#: "If I buy at 3,900 and it goes to 4,100": an entry of his own, which this does not read.
_OWN_ENTRY: Final = re.compile(
    rf"\b(?:buy|bought|sell|sold|short|enter|entered|entry|long)\b[^.?]{{0,30}}\bat\s+"
    rf"(?:{_RUPEE}|{_DOLLAR})?\s*{_NUM}(?!\s*x\b|[\d,.]*\d|[\d,.]*\s*x\b)",
    re.I,
)
_CAPITAL: Final = re.compile(
    rf"\b(?:with|put(?:ting)?|invest(?:ing)?|us(?:e|ing)|of|on|for|buy|short|sell|capital)\s+"
    rf"(?:only\s+)?(?:{_RUPEE}\s*)?(?P<n>{_NUM})"
    + _TIMES.format("m")
    + rf"(?!{_PCT}|\s*x\b|\s*contracts?\b|[\d,.]*\d)",
    re.I,
)
_RUPEES_ALONE: Final = re.compile(
    rf"{_RUPEE}\s*(?P<n>{_NUM})" + _TIMES.format("m") + rf"(?!{_PCT}|[\d,.]*\d)", re.I
)
_LEVERAGE: Final = re.compile(rf"(?<![\d.,])(?P<n>{_NUM})\s*x\b", re.I)
_SHORT: Final = re.compile(r"\b(?:short|shorted|shorting|sell|selling)\b", re.I)
#: "And 5%?" after "if gold falls 2%": the new figure, the old direction.
_INSTEAD: Final = re.compile(rf"\b(?:and|what about|how about)\s+(?P<n>{_NUM}){_PCT}\W*$", re.I)

_SCALE: Final = {"k": 1_000, "t": 1_000, "h": 1_000, "l": 100_000, "c": 10_000_000}


@dataclass(frozen=True, slots=True)
class WhatIf:
    #: Signed percentage he supposes, or None when he named a price or an amount.
    pct: Decimal | None
    level: Decimal | None = None
    #: Signed amount the price moves by, in ``currency``.
    amount: Decimal | None = None
    #: The currency he wrote beside the price; None when he wrote none.
    currency: Literal["inr", "usd"] | None = None
    capital_rupees: Decimal | None = None
    leverage: Decimal | None = None
    short: bool = False


def _value(match: re.Match[str]) -> Decimal:
    number = Decimal(match.group("n").replace(",", ""))
    scale = match.groupdict().get("m")
    return number * _SCALE[scale[0].lower()] if scale else number


def _supposed(question: str) -> tuple[WhatIf, re.Match[str]] | None:
    hit = _MOVES_PCT.search(question) or _PCT_MOVE.search(question)
    if hit is not None:
        instead = _INSTEAD.search(question, hit.end())
        size = _value(instead or hit)
        if not size:
            return None
        return WhatIf(-size if hit.group("d") else size), hit
    hit = _TO_LEVEL.search(question) or _LEVEL_REACHED.search(question)
    by = None if hit is not None else _MOVES_AMOUNT.search(question)
    if by is not None and any(by.group(k) for k in ("r", "u", "r2", "u2")):
        size = _value(by)
        currency: Literal["inr", "usd"] = "inr" if by.group("r") or by.group("r2") else "usd"
        return WhatIf(None, None, -size if by.group("d") else size, currency), by
    if hit is None:
        return None
    said = hit.groupdict()
    rupees = said.get("r") or said.get("r2")
    dollars = said.get("u") or said.get("u2")
    said_in: Literal["inr", "usd"] | None = "inr" if rupees else "usd" if dollars else None
    return WhatIf(None, _value(hit), None, said_in), hit


def parse_what_if(question: str) -> WhatIf | None:
    """The move he supposes, or None when the question is anything else."""
    q = " ".join(question.replace("\u2019", "'").split())
    if _ORDER.search(q) or _PAST.search(q) or _OWN_ENTRY.search(q):
        return None
    if not ((_IF.search(q) and _OUTCOME.search(q)) or _LOSS_ASK.search(q)):
        return None
    found = _supposed(q)
    if found is None:
        return None
    what, hit = found
    # The rest of his words: his capital and leverage are never read from the move itself.
    rest = f"{q[: hit.start()]} . {q[hit.end() :]}"
    capital = _CAPITAL.search(rest) or _RUPEES_ALONE.search(rest)
    leverage = _LEVERAGE.search(rest)
    return replace(
        what,
        capital_rupees=None if capital is None else _value(capital),
        leverage=None if leverage is None else _value(leverage),
        short=bool(_SHORT.search(rest)),
    )


def without_the_supposing(question: str) -> str | None:
    """The question with the supposed move taken out, or None when it supposes nothing.

    The tip screen reads what is left: "would I lose if gold falls 2%" holds
    "would ... fall" without asking whether gold will.
    """
    q = " ".join(question.replace("\u2019", "'").split())
    if parse_what_if(q) is None:
        return None
    found = _supposed(q)
    return None if found is None else f"{q[: found[1].start()]} . {q[found[1].end() :]}"
