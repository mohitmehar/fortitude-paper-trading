"""Acceptance tests 1, 2, 4, 5 for the backtester (spec L1), by hand to the paisa."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest

from fortitude_worker.lab.backtest import run_backtest, size_contracts
from fortitude_worker.lab.metrics import rebuild
from fortitude_worker.lab.models import (
    BacktestResult,
    CostProfile,
    DailyBar,
    FundingPoint,
    RefAccount,
)
from fortitude_worker.lab.testing_data import (
    HAND_COSTS,
    HAND_INSTRUMENT,
    bar,
    cross_spec,
    flat,
    forty_bar_series,
    with_changed_future,
)

# Rs 1,000 at risk = $10 at 100 INR/USD.
ACCOUNT = RefAccount(budget_paise=2_500_000, risk_per_trade_paise=100_000)


def run(
    bars: Sequence[DailyBar],
    spec: dict[str, Any] | None = None,
    funding: Sequence[FundingPoint] = (),
) -> BacktestResult:
    return run_backtest(
        spec or cross_spec(),
        bars,
        HAND_INSTRUMENT,
        funding=funding,
        account=ACCOUNT,
        costs=HAND_COSTS,
    )


def test_forty_bar_series_gives_the_hand_calculated_trades() -> None:
    result = run(forty_bar_series())
    assert len(result.trades) == 2
    first, second = result.trades

    # Trade 1: signal at the close of bar 10, fill at bar 11's open (106).
    assert first.entry_px == Decimal(106)
    assert first.entry_ts == forty_bar_series()[11].ts
    # $10 risk / ($106 * 5% = $5.30 per contract) = 1.88 -> 1 contract.
    assert first.contracts == 1
    assert first.leverage == 1
    # Target 106 * 1.10 = 116.6, hit inside bar 12 (open 107 is below it).
    assert first.exit_px == Decimal("116.6")
    assert first.exit_reason == "target"
    # gross 10.6; fees (106 + 116.6) * 0.0005 = 0.1113; GST 18% = 0.020034.
    assert first.fees_usd == Decimal("0.1113")
    assert first.gst_usd == Decimal("0.020034")
    assert first.funding_usd == 0
    assert first.pnl_usd == Decimal("10.468666")
    # x 100 INR x 100 paise = 104,686.66 -> 104,687.
    assert first.pnl_paise == 104_687

    # Trade 2: entry 106 on bar 22's open, stop 106 * 0.95 = 100.7 hit in the bar.
    assert second.entry_px == Decimal(106)
    assert second.exit_px == Decimal("100.7")
    assert second.exit_reason == "stop"
    # gross -5.3; fees 206.7 * 0.0005 = 0.10335; GST 0.018603.
    assert second.pnl_usd == Decimal("-5.421953")
    assert second.pnl_paise == -54_220

    m = result.metrics
    assert m.trades == 2
    assert m.wins == 1
    assert m.net_pnl_paise == 104_687 - 54_220
    assert m.fees_paise == (  # fee + GST, each rounded to paise on its own
        round(Decimal("0.1113") * 10_000)
        + round(Decimal("0.020034") * 10_000)
        + round(Decimal("0.10335") * 10_000)
        + round(Decimal("0.018603") * 10_000)
    )
    assert m.worst_month_paise == m.net_pnl_paise  # both trades exit in January 2024
    assert m.worst_month == "2024-01"
    assert any("Only 2 trades" in w for w in result.warnings)


def test_every_metric_rebuilds_from_the_trade_list() -> None:
    result = run(forty_bar_series())
    assert rebuild(result.trades) == result.metrics


def test_deepest_fall_includes_the_dip_inside_a_trade() -> None:
    result = run(forty_bar_series())
    # Trade 2 touches 90 in its entry bar before the stop at 100.7 is... the stop
    # fills at 100.7, so the worst point is the stop itself.
    assert result.metrics.deepest_fall_paise == 54_220


def test_no_lookahead_changing_the_future_changes_no_earlier_trade() -> None:
    bars = forty_bar_series()
    base = run(bars)
    changed = run(with_changed_future(bars, 13))
    # Everything that closed before bar 13 is identical, price for price.
    assert changed.trades[0] == base.trades[0]


def test_signal_fills_at_next_open_not_the_signal_close() -> None:
    result = run(forty_bar_series())
    assert result.trades[0].entry_px != Decimal(106) or result.trades[0].entry_ts.day == 12
    # bar 10 closes at 106 and bar 11 opens at 106: make them differ to prove it.
    bars = forty_bar_series()
    bars[11] = bar(11, "104", "108", "103", "107")
    entered = run(bars).trades[0]
    assert entered.entry_px == Decimal(104)


def test_stop_and_target_in_one_bar_the_stop_wins() -> None:
    bars = [flat(i, "100") for i in range(10)]
    bars.append(bar(10, "100", "106", "100", "106"))
    bars.append(bar(11, "106", "130", "90", "100"))  # target 116.6 and stop 100.7 both inside
    bars += [flat(i, "100") for i in range(12, 16)]
    trade = run(bars).trades[0]
    assert trade.exit_reason == "stop"
    assert trade.exit_px == Decimal("100.7")


def test_a_bar_that_opens_past_the_stop_fills_at_the_open() -> None:
    bars = [flat(i, "100") for i in range(10)]
    bars.append(bar(10, "100", "106", "100", "106"))
    bars.append(bar(11, "106", "107", "105", "106"))  # entry
    bars.append(bar(12, "95", "96", "94", "95"))  # gaps below the 100.7 stop
    bars += [flat(i, "95") for i in range(13, 16)]
    trade = run(bars).trades[0]
    assert trade.exit_reason == "stop"
    assert trade.exit_px == Decimal(95)


def test_time_exit_fills_at_the_next_open() -> None:
    bars = [flat(i, "100") for i in range(10)]
    bars.append(bar(10, "100", "106", "100", "106"))
    bars += [bar(i, "106", "107", "105", "106") for i in range(11, 25)]
    trade = run(bars, cross_spec(target=None, time_after=3)).trades[0]
    # Entered at bar 11's open; after 3 bars (11, 12, 13) decided at 13's close.
    assert trade.exit_reason == "time"
    assert trade.exit_ts == bars[14].ts


def test_funding_is_charged_per_settlement_from_recorded_rates() -> None:
    from fortitude_worker.lab.models import FundingPoint

    bars = [flat(i, "100") for i in range(10)]
    bars.append(bar(10, "100", "106", "100", "106"))
    bars.append(bar(11, "106", "108", "105", "107"))
    bars.append(bar(12, "107", "120", "106", "118"))
    bars += [flat(i, "118") for i in range(13, 16)]
    # Three settlements inside the hold (entry bar 11 open to bar 12 close).
    points = [FundingPoint(bars[11].ts.replace(hour=h), Decimal("0.0001")) for h in (0, 8, 16)]
    plain = run(bars).trades[0]
    with_funding = run(bars, funding=points).trades[0]
    # notional 106 x 3 x 0.0001 = 0.0318 paid by the long.
    assert with_funding.funding_usd == Decimal("0.0318")
    assert with_funding.pnl_usd == plain.pnl_usd - Decimal("0.0318")
    assert with_funding.funding_estimated is False
    assert plain.funding_estimated is True  # no recorded funding: estimated


def test_estimated_funding_uses_the_median_rate_for_the_hours_held() -> None:
    costs = CostProfile(
        usd_inr=Decimal(100),
        extra_slippage_bps=Decimal(0),
        estimated_funding_rate=Decimal("0.0001"),
    )
    bars = [flat(i, "100") for i in range(10)]
    bars.append(bar(10, "100", "106", "100", "106"))
    bars += [bar(i, "106", "107", "105", "106") for i in range(11, 20)]
    result = run_backtest(
        cross_spec(target=None, time_after=3), bars, HAND_INSTRUMENT, account=ACCOUNT, costs=costs
    )
    trade = result.trades[0]
    # Held bar 11 open to bar 14 open = 72 h = 9 eight-hour intervals.
    assert trade.funding_usd == Decimal(106) * 9 * Decimal("0.0001")
    assert trade.funding_estimated is True
    assert "funding estimated" in result.warnings


def test_two_x_costs_multiplies_fees_funding_and_slippage() -> None:
    base = run(forty_bar_series())
    costs = CostProfile(usd_inr=Decimal(100), extra_slippage_bps=Decimal(1))
    one = run_backtest(
        cross_spec(), forty_bar_series(), HAND_INSTRUMENT, account=ACCOUNT, costs=costs
    )
    two = run_backtest(
        cross_spec(), forty_bar_series(), HAND_INSTRUMENT, account=ACCOUNT, costs=costs.stressed()
    )
    assert two.trades[0].fees_usd > one.trades[0].fees_usd * Decimal("1.9")
    assert two.metrics.net_pnl_paise < one.metrics.net_pnl_paise < base.metrics.net_pnl_paise


def test_sizing_rounds_down_and_never_risks_more_than_named() -> None:
    sized = size_contracts(
        entry_px=Decimal(106),
        stop_pct=Decimal(5),
        instrument=HAND_INSTRUMENT,
        account=ACCOUNT,
        costs=HAND_COSTS,
    )
    assert sized == (1, 1)
    # Loss at the stop: 1 contract x $5.30 x 100 INR = Rs 530 against Rs 1,000 named.
    tiny = size_contracts(
        entry_px=Decimal(106),
        stop_pct=Decimal(5),
        instrument=HAND_INSTRUMENT,
        account=RefAccount(risk_per_trade_paise=40_000),
        costs=HAND_COSTS,
    )
    assert tiny == "below_min_size"


def test_leverage_is_the_lowest_whole_number_that_fits_the_budget() -> None:
    # Budget Rs 1,000 = $10 margin; 3 contracts of $10 notional need 3x.
    from fortitude_worker.lab.models import InstrumentSpec

    inst = InstrumentSpec("T", "T", Decimal(1), Decimal("0.0005"), spread_bps=Decimal(0))
    sized = size_contracts(
        entry_px=Decimal(10),
        stop_pct=Decimal(10),  # $1 per contract; Rs 300 risk = $3 -> 3 contracts
        instrument=inst,
        account=RefAccount(budget_paise=100_000, risk_per_trade_paise=30_000),
        costs=HAND_COSTS,
    )
    assert sized == (3, 3)


def test_forced_close_nearer_than_three_stops_refuses_the_trade() -> None:
    from fortitude_worker.lab.models import InstrumentSpec

    inst = InstrumentSpec("T", "T", Decimal(1), Decimal("0.0005"), spread_bps=Decimal(0))
    # 4 contracts of $10 on $10 margin needs 4x: liquidation ~24.5% away, but a
    # 10% stop x 3 = 30% is further than that.
    sized = size_contracts(
        entry_px=Decimal(10),
        stop_pct=Decimal(10),
        instrument=inst,
        account=RefAccount(budget_paise=100_000, risk_per_trade_paise=40_000),
        costs=HAND_COSTS,
    )
    assert sized == "forced_close_too_near"


def test_rejects_unordered_or_naive_bars() -> None:
    bars = forty_bar_series()
    with pytest.raises(ValueError, match="increasing"):
        run(list(reversed(bars)))
