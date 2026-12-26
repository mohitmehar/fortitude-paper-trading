"""Metrics, rebuilt from the trade list and nothing else.

"Every number must rebuild from the trade list": the backtester calls ``rebuild``
once at the end, and the card builder, the gate and the tests call it again on
the stored trades. If a stored metric ever differs from ``rebuild(trades)`` the
stored one is wrong.

The equity curve is the closed-trade curve (cumulative P&L at each exit). To
stop that hiding a dip that recovered before the exit, each trade carries
``worst_paise``, the lowest unrealised P&L it touched, and the deepest fall is
measured to that point.
"""

from __future__ import annotations

from collections.abc import Sequence

from fortitude_core.money import Paise
from fortitude_worker.lab.models import Metrics, Trade


def equity_curve(trades: Sequence[Trade]) -> list[tuple[str, int]]:
    """``(exit timestamp ISO, cumulative net P&L in paise)`` after each trade."""
    curve: list[tuple[str, int]] = []
    total = 0
    for trade in sorted(trades, key=lambda t: t.exit_ts):
        total += int(trade.pnl_paise)
        curve.append((trade.exit_ts.isoformat(), total))
    return curve


def deepest_fall_paise(trades: Sequence[Trade]) -> int:
    """Largest peak-to-trough fall, as a positive number of paise."""
    equity = 0
    peak = 0
    deepest = 0
    for trade in sorted(trades, key=lambda t: t.exit_ts):
        low = equity + min(int(trade.worst_paise), int(trade.pnl_paise))
        deepest = max(deepest, peak - low)
        equity += int(trade.pnl_paise)
        peak = max(peak, equity)
        deepest = max(deepest, peak - equity)
    return deepest


def monthly_pnl_paise(trades: Sequence[Trade]) -> dict[str, int]:
    """Net P&L per calendar month (UTC) of exit."""
    months: dict[str, int] = {}
    for trade in trades:
        key = f"{trade.exit_ts.year:04d}-{trade.exit_ts.month:02d}"
        months[key] = months.get(key, 0) + int(trade.pnl_paise)
    return dict(sorted(months.items()))


def rebuild(trades: Sequence[Trade]) -> Metrics:
    months = monthly_pnl_paise(trades)
    if months:
        worst_month, worst_value = min(months.items(), key=lambda item: (item[1], item[0]))
    else:
        worst_month, worst_value = "", 0
    return Metrics(
        trades=len(trades),
        wins=sum(1 for t in trades if t.pnl_paise > 0),
        net_pnl_paise=Paise(sum(int(t.pnl_paise) for t in trades)),
        worst_month_paise=Paise(worst_value),
        worst_month=worst_month,
        deepest_fall_paise=Paise(deepest_fall_paise(trades)),
        fees_paise=Paise(sum(int(t.fees_paise) + int(t.gst_paise) for t in trades)),
        funding_paise=Paise(sum(int(t.funding_paise) for t in trades)),
        slippage_paise=Paise(sum(int(t.slippage_paise) for t in trades)),
    )
