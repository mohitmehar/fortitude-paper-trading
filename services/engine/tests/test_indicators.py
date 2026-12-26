"""Indicator library.

These tests pin the conventions that must match TradingView, because the PRD
requires the chart and the engine to show the same number at the same bar. A
test failing here is usually a convention drifting, not arithmetic breaking.
"""

from __future__ import annotations

import math

import pandas as pd
import pytest

from fortitude_engine.indicators.library import bollinger, ema, macd, rsi, sma, vwap


def series(*values: float) -> pd.Series:
    return pd.Series(list(values), dtype="float64")


class TestSma:
    def test_known_values(self) -> None:
        result = sma(series(1, 2, 3, 4, 5), period=3)
        assert math.isnan(result.iloc[0])
        assert math.isnan(result.iloc[1])
        assert result.iloc[2] == pytest.approx(2.0)
        assert result.iloc[3] == pytest.approx(3.0)
        assert result.iloc[4] == pytest.approx(4.0)

    def test_no_value_until_there_is_enough_history(self) -> None:
        """A partial average would be a different, wrong number."""
        result = sma(series(1, 2), period=5)
        assert result.isna().all()

    def test_rejects_a_nonsense_period(self) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            sma(series(1, 2, 3), period=0)


class TestEma:
    def test_seeds_with_the_sma_like_tradingview(self) -> None:
        """Pine's ta.ema starts from the SMA of the first `period` bars.

        Seeding from the first value instead - pandas' ewm(adjust=False) default -
        would put 1.0 at index 2 here rather than 2.0, and the chart would
        visibly disagree with the backtest for many bars.
        """
        result = ema(series(1, 2, 3, 10, 5), period=3)

        assert math.isnan(result.iloc[1])
        assert result.iloc[2] == pytest.approx(2.0)  # mean(1, 2, 3)
        # alpha = 2/(3+1) = 0.5
        assert result.iloc[3] == pytest.approx(0.5 * 10 + 0.5 * 2.0)  # 6.0
        assert result.iloc[4] == pytest.approx(0.5 * 5 + 0.5 * 6.0)  # 5.5

    def test_differs_from_sma_once_it_gets_going(self) -> None:
        values = series(1, 2, 3, 10, 5)
        assert ema(values, 3).iloc[3] != pytest.approx(sma(values, 3).iloc[3])

    def test_period_one_is_the_series_itself(self) -> None:
        result = ema(series(1, 2, 3), period=1)
        assert result.tolist() == [1.0, 2.0, 3.0]

    def test_too_short_a_series_gives_no_values(self) -> None:
        assert ema(series(1, 2), period=5).isna().all()


class TestRsi:
    def test_unbroken_gains_give_one_hundred(self) -> None:
        """Not NaN, and not a division error: RSI is 100 by definition."""
        result = rsi(series(1, 2, 3, 4, 5, 6), period=2)
        assert result.iloc[-1] == pytest.approx(100.0)

    def test_unbroken_losses_give_zero(self) -> None:
        result = rsi(series(6, 5, 4, 3, 2, 1), period=2)
        assert result.iloc[-1] == pytest.approx(0.0)

    def test_stays_within_bounds(self) -> None:
        values = series(10, 12, 11, 13, 15, 14, 16, 12, 18, 17, 19, 20, 18, 21, 22, 20)
        result = rsi(values, period=14).dropna()
        assert not result.empty
        assert (result >= 0).all()
        assert (result <= 100).all()

    def test_first_bars_have_no_value(self) -> None:
        result = rsi(series(1, 2, 3, 4, 5, 6), period=2)
        assert math.isnan(result.iloc[0])
        assert math.isnan(result.iloc[1])
        assert not math.isnan(result.iloc[2])

    def test_rejects_period_below_two(self) -> None:
        with pytest.raises(ValueError, match="at least 2"):
            rsi(series(1, 2, 3), period=1)


class TestBollinger:
    def test_uses_the_population_deviation_like_tradingview(self) -> None:
        """Population (ddof=0), not pandas' default sample (ddof=1).

        For [1, 3]: population sd is 1.0, sample sd is ~1.414. The sample version
        would draw bands ~41% wider than the chart shows.
        """
        bands = bollinger(series(1, 3), period=2, std_dev=2.0)

        assert bands["middle"].iloc[1] == pytest.approx(2.0)
        assert bands["upper"].iloc[1] == pytest.approx(4.0)
        assert bands["lower"].iloc[1] == pytest.approx(0.0)

    def test_middle_band_is_the_sma(self) -> None:
        values = series(1, 2, 3, 4, 5, 6)
        bands = bollinger(values, period=3)
        pd.testing.assert_series_equal(bands["middle"], sma(values, 3), check_names=False)

    def test_rejects_a_non_positive_deviation(self) -> None:
        with pytest.raises(ValueError, match="std_dev"):
            bollinger(series(1, 2, 3), period=2, std_dev=0)


class TestMacd:
    def test_histogram_is_the_gap_between_the_lines(self) -> None:
        values = series(*[float(v) for v in range(1, 60)])
        result = macd(values)
        row = result.dropna().iloc[-1]
        assert row["histogram"] == pytest.approx(row["macd"] - row["signal"])

    def test_rejects_a_fast_period_that_is_not_faster(self) -> None:
        with pytest.raises(ValueError, match="shorter"):
            macd(series(*[float(v) for v in range(40)]), fast=26, slow=12)

    def test_returns_the_three_expected_columns(self) -> None:
        result = macd(series(*[float(v) for v in range(60)]))
        assert list(result.columns) == ["macd", "signal", "histogram"]


class TestVwap:
    def test_accumulates_across_bars(self) -> None:
        high = low = close = series(10, 20)
        volume = series(1, 1)
        result = vwap(high, low, close, volume)

        assert result.iloc[0] == pytest.approx(10.0)
        assert result.iloc[1] == pytest.approx(15.0)  # (10 + 20) / 2

    def test_resets_at_each_session(self) -> None:
        """Without the reset, day two inherits day one's volume and is wrong."""
        high = low = close = series(10, 20)
        volume = series(1, 1)
        sessions = pd.Series(["2026-10-26", "2026-10-27"])

        result = vwap(high, low, close, volume, session=sessions)

        assert result.iloc[0] == pytest.approx(10.0)
        assert result.iloc[1] == pytest.approx(20.0)

    def test_a_session_with_no_volume_has_no_vwap(self) -> None:
        high = low = close = series(10, 20)
        volume = series(0, 0)
        result = vwap(high, low, close, volume)
        assert result.isna().all()

    def test_weights_by_volume_not_by_bar(self) -> None:
        high = low = close = series(10, 20)
        volume = series(9, 1)
        result = vwap(high, low, close, volume)
        # (10*9 + 20*1) / 10 = 11, not the unweighted 15.
        assert result.iloc[1] == pytest.approx(11.0)


class TestAtr:
    """Volatility-scaled stops are the usual way to place a perp stop."""

    def test_true_range_includes_the_gap_from_the_previous_close(self) -> None:
        from fortitude_engine.indicators.library import true_range

        high = series(10, 12, 11)
        low = series(9, 10, 10)
        close = series(9.5, 11, 10.5)

        ranges = true_range(high, low, close)
        # Bar 0 has no previous close, so its range is just high - low.
        assert ranges.iloc[0] == pytest.approx(1.0)
        # Bar 1: max(12-10, |12-9.5|, |10-9.5|) = 2.5, not the 2.0 span alone.
        assert ranges.iloc[1] == pytest.approx(2.5)

    def test_averages_the_true_range_with_wilders_smoothing(self) -> None:
        from fortitude_engine.indicators.library import atr

        high = series(10, 12, 11, 13, 15)
        low = series(9, 10, 10, 11, 13)
        close = series(9.5, 11, 10.5, 12, 14)

        result = atr(high, low, close, period=2)
        # Bar 0 is dropped (no previous close), so the first average lands at
        # bar 2: mean(2.5, 1.0) = 1.75.
        assert math.isnan(result.iloc[1])
        assert result.iloc[2] == pytest.approx(1.75)

    def test_widens_as_the_market_gets_noisier(self) -> None:
        from fortitude_engine.indicators.library import atr

        calm_high = series(*[10.0 + (i % 2) * 0.1 for i in range(30)])
        calm_low = calm_high - 0.1
        calm_close = calm_high - 0.05

        wild_high = series(*[10.0 + (i % 2) * 3.0 for i in range(30)])
        wild_low = wild_high - 3.0
        wild_close = wild_high - 1.5

        calm = atr(calm_high, calm_low, calm_close, 14).iloc[-1]
        wild = atr(wild_high, wild_low, wild_close, 14).iloc[-1]
        assert wild > calm * 5

    def test_rejects_a_nonsense_period(self) -> None:
        from fortitude_engine.indicators.library import atr

        with pytest.raises(ValueError, match="at least 1"):
            atr(series(1, 2, 3), series(1, 2, 3), series(1, 2, 3), period=0)
