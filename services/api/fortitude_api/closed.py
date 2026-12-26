"""Closed trades and today's result: the durable record of what a close gave.

``GET /v1/trades/closed``. Before this, the only place a closed trade's rupee
result lived after the close reply was the browser that made the close. This
reads the ``positions`` rows the engine closes (the same rows the trades CSV and
the daily summary read, through the same ``closed_trades`` statement), so
Positions' Closed list, the closing receipt, /orders and home's "+Rs X today"
all show one figure from the server, on any device.

Every result is :func:`fortitude_engine.orders.result.net_result_paise` through
``ClosedTrade.net_paise``: the price move less every fee, its GST and the
funding paid. Nothing here adds, rounds or re-derives a figure except the day's
total, which is the sum of those.

Why it closed is a closed set, said in one sentence each. ``close_all`` is the
close-everything button on the STOP screen; pressing STOP itself halts new
trades and closes nothing, so no trade ever closes "because of STOP" alone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from fortitude_api.context import Ctx
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_reporting import ClosedTrade
from fortitude_core.instruments import BY_SYMBOL
from fortitude_core.timeutil import trading_day_bounds

__all__ = [
    "ClosedTradeOut",
    "ClosedTradesOut",
    "TodayOut",
    "closed_by",
    "closed_trades",
]

ClosedBy = Literal[
    "own_tap",
    "close_all",
    "stop_hit",
    "target_hit",
    "strategy_exit",
    "forced_close",
    "reset",
    "other",
]

#: ``positions.exit_reason`` (0023) to what he did or what happened.
_CLOSED_BY: Final[dict[str, ClosedBy]] = {
    "manual": "own_tap",
    "stop_button": "close_all",
    "stop": "stop_hit",
    "target": "target_hit",
    "strategy": "strategy_exit",
    "forced": "forced_close",
    "reset": "reset",
}

_WHY: Final[dict[ClosedBy, str]] = {
    "own_tap": "You closed it.",
    "close_all": "You closed everything at once from STOP.",
    "stop_hit": "Its stop was hit.",
    "target_hit": "It reached its target.",
    "strategy_exit": "The strategy or rule that opened it closed it: its exit rule was met.",
    "forced_close": "It was closed by force: the margin behind it ran out.",
    "reset": "It was closed when you started your paper account again.",
    "other": "It was closed.",
}

#: How far back the list goes. (Assumption) the screens show the last few.
MAX_LIMIT: Final = 200


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClosedTradeOut(_Out):
    trade_id: str
    order_id: str = Field(description="The entry order's Fortitude id; its why page.")
    close_order_id: str | None = Field(
        description="The order whose fill closed it (close, stop or target), when known."
    )
    symbol: str
    display_name: str = Field(description='The short name: "Silver".')
    note: str | None = Field(description='What it tracks: "Tracks the SLV silver fund".')
    direction: Literal["long", "short"]
    opened_at: datetime
    closed_at: datetime
    contracts: int
    fees_paise: int = Field(description="Both fees, GST not included.")
    gst_paise: int
    funding_paise: int = Field(description="Funding the trade paid; never negative.")
    gross_paise: int = Field(description="The price move alone.")
    net_paise: int = Field(
        description="The result: gross less fees, GST and funding. Negative is a loss."
    )
    closed_by: ClosedBy
    why_closed: str = Field(description="One sentence: why it closed.")


class TodayOut(_Out):
    day_start: datetime = Field(description="00:00 UTC, 05:30 IST: the trading day's start.")
    result_paise: int = Field(
        description=(
            "Every trade closed since the day started, net, added up. A reset's "
            "closes are left out: starting again is not a result."
        )
    )
    trades: int


class ClosedTradesOut(_Out):
    trades: list[ClosedTradeOut]
    today: TodayOut


def closed_by(exit_reason: str | None) -> ClosedBy:
    return _CLOSED_BY.get(exit_reason or "", "other")


def _out(t: ClosedTrade) -> ClosedTradeOut:
    catalogue = BY_SYMBOL.get(t.symbol)
    by = closed_by(t.exit_reason)
    return ClosedTradeOut(
        trade_id=str(t.trade_id),
        order_id=t.order_id,
        close_order_id=t.close_order_id,
        symbol=t.symbol,
        display_name=catalogue.display_name if catalogue else t.instrument,
        note=catalogue.note if catalogue else None,
        direction=t.direction,
        opened_at=t.opened_at,
        closed_at=t.closed_at,
        contracts=t.contracts,
        fees_paise=t.fees_paise,
        gst_paise=t.gst_paise,
        funding_paise=t.funding_paise,
        gross_paise=t.gross_paise,
        net_paise=t.net_paise,
        closed_by=by,
        why_closed=_WHY[by],
    )


async def closed_trades(ctx: Ctx, tx: UserTx, limit: int) -> ClosedTradesOut:
    """His closed trades, newest first, and what today's closes came to."""
    await require_gate_complete(ctx, tx)
    start, _ = trading_day_bounds(ctx.now())
    recent = await tx.closed_trades(None, None, min(limit, MAX_LIMIT))
    today = [t for t in await tx.closed_trades(start, None, 5000) if t.exit_reason != "reset"]
    return ClosedTradesOut(
        trades=[_out(t) for t in recent],
        today=TodayOut(
            day_start=start,
            result_paise=sum(t.net_paise for t in today),
            trades=len(today),
        ),
    )
