"""What a rule may say, in one place.

The grammar itself is ``packages/schemas/json/rules_spec.v1.json`` (Module 7
wrote it; this module's parser targets it, not a schema of its own). This file
holds the parts the schema cannot: the eight instruments and what people call
them, the closed list of "I can't do that yet" reasons with the plain sentence
for each, and the limits that are product decisions.

Every number marked (Assumption) is a field of :class:`RulesLimits`, so the
owner changes it in one place. Nothing in here is a rupee amount held as a
``float``: rupees are integer paise, percentages are ``Decimal``.

Rule 9: nothing here names the venue.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Final

__all__ = [
    "ALIASES",
    "INSTRUMENT_NAMES",
    "NEAREST_INSTRUMENT",
    "REASON_TEXT",
    "SUPPORTED_SUMMARY",
    "US_SESSION_INSTRUMENTS",
    "Reason",
    "RulesLimits",
    "resolve_instrument",
]

#: Internal key -> how it reads in a sentence. The eight beta instruments
#: (Assumption: the keys follow the ones the lab's launch strategies already use,
#: GOLD, NASDAQ100 and SP500; the other five follow the same pattern).
INSTRUMENT_NAMES: Final[Mapping[str, str]] = {
    "GOLD": "gold",
    "SILVER": "silver",
    "OIL": "oil",
    "NASDAQ100": "the Nasdaq 100",
    "SP500": "the S&P 500",
    "NVIDIA": "Nvidia",
    "TESLA": "Tesla",
    "APPLE": "Apple",
}

#: Instruments that stop trading when the US market is shut (silver and oil track
#: US funds; see fortitude_core.instruments).
US_SESSION_INSTRUMENTS: Final = frozenset(
    {"SILVER", "OIL", "NASDAQ100", "SP500"} | {"NVIDIA", "TESLA", "APPLE"}
)

#: What traders call them. Matched on the lower-cased, punctuation-light string.
ALIASES: Final[Mapping[str, str]] = {
    "gold": "GOLD",
    "xau": "GOLD",
    "xauusd": "GOLD",
    "xaut": "GOLD",
    "silver": "SILVER",
    "xag": "SILVER",
    "slv": "SILVER",
    "oil": "OIL",
    "crude": "OIL",
    "crude oil": "OIL",
    "wti": "OIL",
    "uso": "OIL",
    "nasdaq": "NASDAQ100",
    "nasdaq100": "NASDAQ100",
    "nasdaq 100": "NASDAQ100",
    "nasdaq-100": "NASDAQ100",
    "qqq": "NASDAQ100",
    "ndx": "NASDAQ100",
    "s&p": "SP500",
    "s&p 500": "SP500",
    "s&p500": "SP500",
    "sp500": "SP500",
    "sp 500": "SP500",
    "spx": "SP500",
    "spy": "SP500",
    "nvidia": "NVIDIA",
    "nvda": "NVIDIA",
    "tesla": "TESLA",
    "tsla": "TESLA",
    "apple": "APPLE",
    "aapl": "APPLE",
}

#: Names that are not one of the eight, and the nearest of the eight (decided by
#: code, never by the model). ``None`` means there is no sensible neighbour.
NEAREST_INSTRUMENT: Final[Mapping[str, str | None]] = {
    "microsoft": "NASDAQ100",
    "amazon": "NASDAQ100",
    "google": "NASDAQ100",
    "alphabet": "NASDAQ100",
    "meta": "NASDAQ100",
    "dow": "SP500",
    "dow jones": "SP500",
    "russell": "SP500",
    "platinum": "SILVER",
    "copper": "SILVER",
    "palladium": "SILVER",
    "brent": "OIL",
    "natural gas": "OIL",
    "bitcoin": None,
    "btc": None,
    "ethereum": None,
    "eth": None,
    "nifty": None,
    "sensex": None,
}


def resolve_instrument(raw: object) -> str | None:
    """Map whatever the model wrote to one of the eight keys, or ``None``."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.upper() in INSTRUMENT_NAMES:
        return text.upper()
    return ALIASES.get(" ".join(text.lower().split()))


class Reason(StrEnum):
    """Why part of a message cannot become a rule. A closed set (spec 08)."""

    INDICATOR_NOT_SUPPORTED = "INDICATOR_NOT_SUPPORTED"
    TOO_MANY_CONDITIONS = "TOO_MANY_CONDITIONS"
    WINDOW_TOO_SHORT = "WINDOW_TOO_SHORT"
    NEWS_OR_VIEW = "NEWS_OR_VIEW"
    INSTRUMENT_NOT_AVAILABLE = "INSTRUMENT_NOT_AVAILABLE"
    NEEDS_FUTURE_OR_OUTSIDE_DATA = "NEEDS_FUTURE_OR_OUTSIDE_DATA"
    TIP_REQUEST = "TIP_REQUEST"
    NO_STOP_POSSIBLE = "NO_STOP_POSSIBLE"
    # Added by this module (each is a case the spec's table does not name).
    TIME_OR_SESSION_NOT_YET = "TIME_OR_SESSION_NOT_YET"
    TOO_MANY_CASES = "TOO_MANY_CASES"
    ONE_INSTRUMENT_ONLY = "ONE_INSTRUMENT_ONLY"
    VALUE_OUT_OF_RANGE = "VALUE_OUT_OF_RANGE"
    OFF_TOPIC = "OFF_TOPIC"
    LINK_OR_IMAGE = "LINK_OR_IMAGE"
    TRAILING_STOP_NOT_YET = "TRAILING_STOP_NOT_YET"
    LEVERAGE_NOT_A_RULE = "LEVERAGE_NOT_A_RULE"


#: The sentence the trader reads for each reason. Fixed wording written here, not
#: by the model (rule 4: no model text on a card).
REASON_TEXT: Final[Mapping[Reason, str]] = {
    Reason.INDICATOR_NOT_SUPPORTED: "I can't use that indicator yet.",
    Reason.TOO_MANY_CONDITIONS: "A rule can have up to 3 conditions to enter and 3 to exit.",
    Reason.WINDOW_TOO_SHORT: "A price change needs a window of at least one hour.",
    Reason.NEWS_OR_VIEW: "I can't trade on news or a view yet. Rules read prices only.",
    Reason.INSTRUMENT_NOT_AVAILABLE: "That isn't one of the instruments you can trade here.",
    Reason.NEEDS_FUTURE_OR_OUTSIDE_DATA: "I can't read events or data from outside prices yet.",
    Reason.TIP_REQUEST: "I can't say what to buy. I can write down a rule you choose.",
    Reason.NO_STOP_POSSIBLE: "Every rule needs a stop, so I can't write one without it.",
    Reason.TIME_OR_SESSION_NOT_YET: (
        "I can't read that time or session rule yet. I can use a clock time on the quarter "
        "hour, a day of the week, or the US market's open, close or hours."
    ),
    Reason.TOO_MANY_CASES: "A strategy can have up to 5 cases.",
    Reason.ONE_INSTRUMENT_ONLY: "One strategy trades one instrument. Make a second strategy.",
    Reason.VALUE_OUT_OF_RANGE: "One of the numbers is outside what a rule can use.",
    Reason.OFF_TOPIC: "I only help write trading rules.",
    Reason.LINK_OR_IMAGE: "Links and screenshots aren't supported yet. Type the rule.",
    Reason.TRAILING_STOP_NOT_YET: "Trailing and breakeven stops aren't available yet.",
    Reason.LEVERAGE_NOT_A_RULE: "Leverage is picked by Fortitude, never above 5x.",
}

SUPPORTED_SUMMARY: Final = (
    "Rules can use a price change over hours or days, a moving average (SMA or EMA), RSI, a "
    "new N-day high or low, a price level, a time of day, days of the week, or the US market's "
    "open, close or hours, with up to 3 conditions to enter and 3 to exit."
)


@dataclass(frozen=True, slots=True)
class RulesLimits:
    """Every number here is an (Assumption) from spec 08, kept in one place."""

    max_message_chars: int = 600
    max_cases: int = 5
    max_turns: int = 20
    max_conditions: int = 3
    #: Fewer trades than this in one case: "Too few trades to judge".
    min_case_trades: int = 10
    #: Risk bounds. The 2% ceiling is K1; the floor is the spec's Rs 50.
    min_risk_paise: int = 5_000
    max_risk_share_bps: int = 200
    default_risk_paise: int = 50_000
    stop_min_pct: Decimal = Decimal("0.1")
    stop_max_pct: Decimal = Decimal(20)
    target_min_pct: Decimal = Decimal("0.1")
    target_max_pct: Decimal = Decimal(100)
    change_min_pct: Decimal = Decimal("0.1")
    change_max_pct: Decimal = Decimal(50)
    #: "Target default: twice the risk" (spec), only when he gave no exit at all.
    default_target_multiple: Decimal = Decimal(2)
