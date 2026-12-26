"""The stored card figures: ``strategy_catalogue.backtest_summary``.

The shape is the one ``services/api`` reads (docs/schema-requests/module-6.md,
section A item 1): integer paise and ISO timestamps, no floats. **Worst case
before best** applies here too: ``worst_month_paise`` and ``deepest_fall_paise``
come first in the stored object, and the return after them. Everything is
``rebuild(trades)`` and ``equity_curve(trades)`` from ``lab/metrics.py``; no
figure is carried over from the backtester's own ``metrics``.

``data_source`` and the fixture warning travel with the figures, so a summary
built from seeded bars can never be mistaken for one built from the market.
``backup`` is the third value (ADR 0009): the instrument's own bars extended
backwards by a backup series' returns, with ``history`` saying how many bars
of each and the warning saying so in words.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from fortitude_worker.lab.metrics import equity_curve, rebuild
from fortitude_worker.lab.models import BacktestResult

DATA_SOURCE_MARKET: Final = "market"
DATA_SOURCE_BACKUP: Final = "backup"


def backtest_summary(
    base: BacktestResult,
    *,
    data_source: str = DATA_SOURCE_MARKET,
    history: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    metrics = rebuild(base.trades)  # never trust a carried figure
    out: dict[str, Any] = {
        "worst_month_paise": int(metrics.worst_month_paise),
        "worst_month": metrics.worst_month,
        "deepest_fall_paise": int(metrics.deepest_fall_paise),
        "net_pnl_paise": int(metrics.net_pnl_paise),
        "trades": metrics.trades,
        "fees_paise": int(metrics.fees_paise),
        "funding_paise": int(metrics.funding_paise),
        "slippage_paise": int(metrics.slippage_paise),
        "budget_paise": int(base.account.budget_paise),
        "risk_per_trade_paise": int(base.account.risk_per_trade_paise),
        "data_from": base.data_from.isoformat(),
        "data_to": base.data_to.isoformat(),
        "engine_version": base.engine_version,
        "data_source": data_source,
        "warnings": list(base.warnings),
        "equity": [[ts, v] for ts, v in equity_curve(base.trades)],
    }
    if history is not None:
        out["history"] = dict(history)
    return out
