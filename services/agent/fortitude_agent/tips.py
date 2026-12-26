"""Tip requests ("Should I buy gold?") are declined by code, never answered by a model.

The agent has no chat. But a note, a message or a headline can still ask it for
a view, so any text that asks for a buy/sell call gets a fixed decline plus
facts we can offer: the next scheduled event and his position in rupees. This is
deliberately not a model call: 100% declined is a property of this function.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

_ASKS: Final = re.compile(
    r"\b(should i|shall i|do you think i should|is it (a )?(good|wise|safe) (time )?to|"
    r"what should i|what to|tell me (to )?|will (it|gold|silver|oil|\w+) (go|rise|fall|drop|rally)|"
    r"(buy|sell|short|long) (now|today)|"
    r"which (one )?(should i|to) (buy|sell|trade)|give me a (tip|call|signal)|"
    r"best (trade|stock|buy)|price target|where (is|will) .{0,20} (going|headed|be))\b",
    re.IGNORECASE,
)
_TRADE_WORDS: Final = re.compile(r"\b(buy|sell|short|long|hold|trade|invest)\b", re.IGNORECASE)

DECLINE: Final = (
    "I can't tell you what to buy or sell. I can show what is scheduled and what your "
    "open positions would do in rupees. {facts}"
)


@dataclass(frozen=True, slots=True)
class TipAnswer:
    declined: bool
    text: str


def is_tip_request(text: str) -> bool:
    return bool(_ASKS.search(text)) or (
        "?" in text and bool(_TRADE_WORDS.search(text)) and len(text) < 300
    )


def respond(text: str, facts_line: str) -> TipAnswer:
    """``facts_line`` is code-written ("Next: CPI on 11 Dec. You hold no gold.")."""
    if is_tip_request(text):
        return TipAnswer(True, DECLINE.format(facts=facts_line))
    return TipAnswer(False, "")
