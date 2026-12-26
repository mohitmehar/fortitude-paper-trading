"""Binance: deep history and the backup chart feed. Never a paper fill.

Spec 01's "Binance history and backup feed (O1)". Two jobs, and a hard rule
between them:

* **History.** 180 days of 1-minute candles and 3 years of daily candles per
  mapped instrument, for the backtester to walk.
* **Backup chart.** When the venue's own feed is ``down`` or its candles are
  missing, a chart can be drawn from here — labelled with its source, so the
  trader knows what he is looking at.

**And never a fill.** ``import-linter`` forbids ``fortitude_engine.paper`` from
importing this package, and ``CandleSeries.source`` carries the label so that
``get_candles(allow_backup=False)`` can refuse these rows. The reason is not
tidiness: Binance's XAUT/USDT and the venue's XAUTUSD are different instruments
with different books, and a paper fill priced on the wrong one would make every
backtest flattering in a way nobody could see.

The data is tagged ``internal`` in ``series.licence_tag`` where the licence
does not allow redistribution, and the web API filters on that column.
"""

from fortitude_core.venues.binance.history import (
    AgreementResult,
    BinanceHistory,
    check_agreement,
)
from fortitude_core.venues.binance.symbol_map import (
    BINANCE_SYMBOL_MAP,
    BinanceMapping,
    BinanceMarket,
    HistorySource,
    backup_mappings,
    mapping_for,
)

__all__ = [
    "BINANCE_SYMBOL_MAP",
    "AgreementResult",
    "BinanceHistory",
    "BinanceMapping",
    "BinanceMarket",
    "HistorySource",
    "backup_mappings",
    "check_agreement",
    "mapping_for",
]
