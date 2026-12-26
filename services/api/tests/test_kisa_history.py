"""His record, from the closed trades the engine wrote: every sum made by code.

P&L today, this week and all time, win rate, fees, best and worst instrument,
why a stop hit, and why his latest refused order was refused.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from test_kisa_answers import Reads, tools, values

from fortitude_api.kisa.history import record_of, week_start
from fortitude_api.kisa.tools import KisaEnv, gather
from fortitude_api.store_reporting import ClosedTrade
from fortitude_engine.trading.models import OrderView

NOW = datetime(2026, 11, 25, 6, 0, tzinfo=UTC)  # Wednesday, 11:30 IST


def closed(
    symbol: str,
    gross: int,
    *,
    at: datetime,
    fees: int = 1_000,
    gst: int = 180,
    reason: str = "manual",
) -> ClosedTrade:
    return ClosedTrade(
        trade_id=uuid4(),
        order_id=f"FT-{symbol[:3]}",
        instrument=symbol,
        direction="long",
        opened_at=at - timedelta(hours=1),
        closed_at=at,
        entry_price="1",
        exit_price="2",
        contracts=1,
        leverage="3",
        fees_paise=fees,
        gst_paise=gst,
        funding_paise=0,
        gross_paise=gross,
        exit_reason=reason,
        mode="manual",
        strategy_name=None,
        symbol=symbol,
    )


TRADES = [
    closed("XAUTUSD", 51_180, at=NOW - timedelta(hours=2)),  # today, net +500
    closed("SLVONUSD", -28_820, at=NOW - timedelta(days=1), reason="stop"),  # this week, -300
    closed("XAUTUSD", 21_180, at=NOW - timedelta(days=10)),  # older, +200
    closed("OILUSD", 999_999, at=NOW - timedelta(hours=1), reason="reset"),  # never counted
]


def env(trades: list[ClosedTrade], orders: list[Any] | None = None, why: Any = None) -> KisaEnv:
    class R(Reads):
        async def orders(self, user_id: Any, limit: int) -> list[Any]:
            return orders or []

    async def none(*_: Any) -> Any:
        return None

    async def read_closed(since: Any) -> list[ClosedTrade]:
        return sorted(trades, key=lambda t: t.closed_at, reverse=True)

    async def read_why(ref: str) -> Any:
        return why

    return KisaEnv(uuid4(), R([]), NOW, none, none, closed=read_closed, order_why=read_why)


def test_the_week_starts_on_monday_at_the_trading_day_start() -> None:
    assert week_start(NOW) == datetime(2026, 11, 23, tzinfo=UTC)


def test_the_record_sums_the_engines_net_results_and_leaves_resets_out() -> None:
    rec = record_of(TRADES, lambda t: t.symbol)
    assert rec.trades == 3
    assert rec.result_paise == 50_000 - 30_000 + 20_000
    assert (rec.wins, rec.losses) == (2, 1)
    assert str(rec.win_rate_pct) == "66.7"
    assert rec.fees_paise == 3 * 1_180
    assert rec.best == ("XAUTUSD", 70_000)
    assert rec.worst == ("SLVONUSD", -30_000)


def test_history_questions_route_to_the_history_tool() -> None:
    for q in (
        "What's my P&L this week?",
        "How much have I made so far?",
        "what is my win rate",
        "How much have I paid in fees?",
        "Which instrument is my best?",
        "Why did my stop hit on silver?",
        "Show my closed trades",
    ):
        assert "history" in {n for n, _ in tools(q)}, q
    assert "refusal_why" in {n for n, _ in tools("Why was my order rejected?")}


async def test_results_by_period_win_rate_fees_and_best_and_worst() -> None:
    v = values(await gather(env(TRADES), "how am I doing this week?"))
    assert v["Result today (since 05:30 IST), after fees"] == "+₹500.00 from 1 closed trades"
    assert v["Result this week (since Monday 05:30 IST), after fees"] == (
        "+₹200.00 from 2 closed trades"
    )
    assert v["Result all time, after fees"] == "+₹400.00 from 3 closed trades"
    assert v["Win rate, all time"] == "66.7% (2 won, 1 lost, of 3)"
    assert v["Fees paid, all time, GST included"] == "₹35.40"
    assert v["Instrument that made the most, all time"] == "Gold, +₹700.00"
    assert v["Instrument that lost the most, all time"] == "Silver, -₹300.00"


async def test_why_a_stop_hit_is_the_closed_trades_own_reason() -> None:
    pack = await gather(env(TRADES), "Why did my stop hit on silver?")
    v = values(pack)
    assert v["Recent close: Silver long"].endswith("because its stop was hit")
    assert v["Result in Silver all time, after fees"] == "-₹300.00 from 1 closed trades"
    hrefs = {f.href for f in pack.facts if f.label.startswith("Recent close")}
    assert hrefs == {"/orders/FT-SLV/why"}


async def test_no_closed_trades_says_so() -> None:
    v = values(await gather(env([]), "what is my win rate"))
    assert v["Closed trades"] == "none yet"


async def test_a_refused_order_is_explained_by_the_why_pages_own_lines() -> None:
    order = OrderView(
        "FT-1125-0003",
        "XAUTUSD",
        "Gold",
        "entry",
        "long",
        "market",
        5,
        0,
        None,
        None,
        "rejected",
        "Prices are too old to fill against, so nothing was placed.",
        NOW,
    )
    why = {
        "sections": [
            {
                "title": "Risk checks",
                "lines": ["Check 6 blocked it. The price is stale (pre send)"],
            },
            {"title": "What happened", "lines": ["Filled 0 of 5."]},
        ]
    }
    v = values(await gather(env([], [order], why), "Why was my order rejected?"))
    assert v["Latest refused order: Gold entry"].startswith("rejected (Prices are too old")
    assert (
        v["Why it was refused (Risk checks)"] == "Check 6 blocked it. The price is stale (pre send)"
    )


async def test_no_refused_order_says_where_a_blocked_card_is_explained() -> None:
    v = values(await gather(env([], []), "why was my trade blocked?"))
    assert v["Refused orders among your last ten"].startswith("none.")
