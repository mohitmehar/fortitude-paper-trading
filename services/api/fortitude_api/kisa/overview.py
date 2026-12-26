"""'Market update', 'top movers today': every market at once, read and worded by code.

A trader who names no market still means something: how all of them are doing.
This module recognises that request and words the lines; the tool that reads
the prices, candles, calendar and headlines is ``tools._market_overview``. No
model is asked, so the answer costs nothing and works when the model does not.

Everything here is about now and the past. "Market outlook" is a request for a
view and is declined by the screen before this is reached.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final

from fortitude_api.kisa.moves import Since
from fortitude_core.timeutil import to_ist

__all__ = [
    "BIGGEST_FALL",
    "BIGGEST_RISE",
    "HEADLINES",
    "NEXT_EVENT",
    "REOPEN",
    "Overview",
    "biggest",
    "move_words",
    "read_overview",
    "when_ist",
]

BIGGEST_RISE: Final = "Biggest rise today"
BIGGEST_FALL: Final = "Biggest fall today"
REOPEN: Final = "Closed markets open"
NEXT_EVENT: Final = "Next event on the calendar"
HEADLINES: Final = "Headlines"

_WHAT: Final = r"\bwhat(?:'?s| is| has| have)?"
_MARKETS: Final = r"(?:the |all |all the )?markets?"
#: "Market update", "how are the markets doing", "what's happening in the market".
_UPDATE: Final = re.compile(
    r"\bmarkets?(?:'s)? (?:updates?|summary|overview|wrap(?:[- ]?up)?|recap|report|snapshot|"
    r"news|prices|performance)\b"
    r"|\b(?:updates?|summary|overview|recap|snapshot|report|news) (?:on|of|for|about|from) "
    rf"{_MARKETS}\b"
    rf"|\bhow(?:'?s| is| are| did| have| has)? {_MARKETS} (?:been )?(?:doing|do|done|looking|"
    r"performing|performed|perform|moving|moved|move|going|today|now)\b"
    rf"|^\W*how(?:'?s| is| are) {_MARKETS}\W*$"
    rf"|{_WHAT} (?:been )?(?:happening|happened|going on|up|new) (?:in|with|on|across|to) "
    rf"{_MARKETS}\b"
    r"|\b(?:all|live|every|all the) (?:market |live )?(?:prices|markets)\b"
    r"|\blive (?:market )?data\b"
    r"|^\W*(?:the )?markets?(?: today| now| right now)?\W*$",
    re.I,
)
#: "Top movers", "biggest losers today", "which market moved the most".
_MOVERS: Final = re.compile(
    r"\b(?:top|biggest|largest|main) (?:market )?(?:movers?|gainers?|losers?|risers?|fallers?)\b"
    r"|\b(?:best|worst) performers?\b"
    rf"|{_WHAT} (?:up|down)(?= today| now)"
    rf"|{_WHAT} (?:moved|moving)(?: the)?(?: most)?(?= today| now|\W*$)"
    r"|\bwhich markets? (?:is|are|has|have)? ?(?:moved|moving|up|down|rose|fell)"
    r"(?: the)?(?: most)?\b",
    re.I,
)
#: "My biggest losers" is about his own trades, not the markets.
_HIS: Final = re.compile(r"\b(?:my|mine|i|i've|i'm)\b", re.I)


@dataclass(frozen=True, slots=True)
class Overview:
    movers: bool
    #: The question without the words that asked for the overview.
    rest: str


def read_overview(question: str) -> Overview | None:
    """The request for all markets in ``question``, or None. The caller rules out a named one."""
    q = " ".join(question.replace("\u2019", "'").split())
    movers = bool(_MOVERS.search(q)) and not _HIS.search(q)
    if not movers and not _UPDATE.search(q):
        return None
    rest = _UPDATE.sub(" ", q)
    return Overview(movers, _MOVERS.sub(" ", rest) if movers else rest)


def when_ist(moment: datetime) -> str:
    return f"{to_ist(moment):%a %d %b, %H:%M} IST"


def move_words(move: Since) -> str:
    """ "up 0.42%". Below a hundredth of a percent there is no figure worth a sign."""
    if not move.pct:
        return "unchanged"
    return f"{'up' if move.change > 0 else 'down'} {move.pct}%"


def biggest(moves: Sequence[tuple[str, Since]]) -> dict[str, str]:
    """The largest rise and the largest fall, by percentage. Either may be missing."""

    def signed(move: Since) -> Decimal:
        pct = move.pct or Decimal(0)
        return pct if move.change > 0 else -pct

    out: dict[str, str] = {}
    if not moves:
        return out
    name, move = max(moves, key=lambda m: signed(m[1]))
    if signed(move) > 0:
        out[BIGGEST_RISE] = f"{name}, {move_words(move)}"
    name, move = min(moves, key=lambda m: signed(m[1]))
    if signed(move) < 0:
        out[BIGGEST_FALL] = f"{name}, {move_words(move)}"
    return out
