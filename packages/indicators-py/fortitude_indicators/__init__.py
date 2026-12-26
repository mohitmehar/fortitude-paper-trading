"""Fortitude's indicator library (decision D7).

"The indicator library lives in Module 4, with golden tests. Modules 7 and 8
import it, so charts and rules compute identically."

It is its own package, not a folder in the web app, because the backtester and
the rules evaluator are Python and cannot import from Next.js. The golden tests
in ``tests/golden`` are the contract: a refactor that moves a number a rule
depends on fails them.
"""

from fortitude_indicators.series import (
    Bar,
    Bollinger,
    Macd,
    atr,
    bollinger,
    ema,
    macd,
    rsi,
    sma,
    vwap,
)

__all__ = [
    "INDICATOR_VERSION",
    "Bar",
    "Bollinger",
    "Macd",
    "atr",
    "bollinger",
    "ema",
    "macd",
    "rsi",
    "sma",
    "vwap",
]

# 1.1.0: ATR joined the six spec 01 names (RECONCILE item 1b). A minor bump,
# not a patch - `backtests.indicator_version` records this string, and a run
# that could compute a stop distance is not the same run as one that could not.
# No existing value moved, which is what keeps it minor rather than major.
INDICATOR_VERSION = "1.1.0"
