"""Indicator library.

PRD principle 9: "Charts and engine agree. An indicator on a chart shows exactly
the value the backtest used at that bar."

That makes these definitions a compatibility contract, not a free choice. Where
a convention is ambiguous, we follow TradingView's Pine `ta.*` functions,
because the chart is what the trader reads and believes:

- EMA seeds with the SMA of the first `period` bars (Pine `ta.ema`), NOT with
  the first value, which is what pandas' `ewm(adjust=False)` does alone.
- RSI uses Wilder's smoothing (Pine `ta.rma`), alpha = 1/period, not 2/(n+1).
- Bollinger bands use the population standard deviation (ddof=0), as Pine does.

Every function returns a Series aligned to the input index, with NaN for bars
that do not yet have enough history. The evaluator treats NaN as "condition not
met" rather than guessing.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

__all__ = [
    "atr",
    "bollinger",
    "ema",
    "macd",
    "rsi",
    "sma",
    "vwap",
]


def _check_period(period: int) -> None:
    if period < 1:
        raise ValueError(f"period must be at least 1, got {period}")


def sma(series: pd.Series, period: int) -> pd.Series:
    """Simple moving average."""
    _check_period(period)
    return series.rolling(window=period, min_periods=period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential moving average, seeded the way TradingView seeds it.

    Pine's `ta.ema` starts from the SMA of the first `period` values, then
    applies the recursive formula. Seeding from the first value instead (pandas'
    default) leaves a visible gap against the chart for many bars.
    """
    _check_period(period)
    if period == 1:
        return series.astype("float64").copy()

    values = series.to_numpy(dtype="float64")
    out = np.full(values.shape, np.nan, dtype="float64")

    if len(values) < period:
        return pd.Series(out, index=series.index, name=series.name)

    alpha = 2.0 / (period + 1.0)
    seed = values[:period].mean()
    out[period - 1] = seed

    previous = seed
    for i in range(period, len(values)):
        previous = alpha * values[i] + (1.0 - alpha) * previous
        out[i] = previous

    return pd.Series(out, index=series.index, name=series.name)


def _rma(series: pd.Series, period: int) -> pd.Series:
    """Wilder's smoothing, Pine's `ta.rma`. Seeded with the first SMA."""
    values = series.to_numpy(dtype="float64")
    out = np.full(values.shape, np.nan, dtype="float64")

    if len(values) < period:
        return pd.Series(out, index=series.index, name=series.name)

    alpha = 1.0 / period
    seed = values[:period].mean()
    out[period - 1] = seed

    previous = seed
    for i in range(period, len(values)):
        previous = alpha * values[i] + (1.0 - alpha) * previous
        out[i] = previous

    return pd.Series(out, index=series.index, name=series.name)


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Relative strength index, using Wilder's smoothing.

    Returns 0-100. A run of bars with no losses gives 100, which is correct
    rather than a division error.
    """
    _check_period(period)
    if period < 2:
        raise ValueError("RSI needs a period of at least 2")

    change = series.astype("float64").diff()
    gains = change.clip(lower=0.0)
    losses = (-change).clip(lower=0.0)

    avg_gain = _rma(gains.iloc[1:], period)
    avg_loss = _rma(losses.iloc[1:], period)

    # Reindex onto the original index; bar 0 has no change and stays NaN.
    avg_gain = avg_gain.reindex(series.index)
    avg_loss = avg_loss.reindex(series.index)

    rs = avg_gain / avg_loss
    result = 100.0 - (100.0 / (1.0 + rs))

    # All-gain stretches divide by zero: RSI is 100 by definition, not NaN.
    result = result.where(avg_loss != 0, 100.0)
    # All-loss stretches give 0.
    result = result.where(~((avg_gain == 0) & (avg_loss > 0)), 0.0)
    # Keep NaN where there is simply not enough history yet.
    result = result.where(avg_gain.notna() & avg_loss.notna(), np.nan)

    return pd.Series(result.to_numpy(dtype="float64"), index=series.index, name="rsi")


def macd(
    series: pd.Series,
    *,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> pd.DataFrame:
    """MACD line, its signal line and the histogram between them."""
    for value in (fast, slow, signal):
        _check_period(value)
    if fast >= slow:
        raise ValueError(f"fast period ({fast}) must be shorter than slow ({slow})")

    macd_line = ema(series, fast) - ema(series, slow)
    signal_line = ema(macd_line.dropna(), signal).reindex(series.index)

    return pd.DataFrame(
        {
            "macd": macd_line,
            "signal": signal_line,
            "histogram": macd_line - signal_line,
        },
        index=series.index,
    )


def bollinger(
    series: pd.Series,
    *,
    period: int = 20,
    std_dev: float = 2.0,
) -> pd.DataFrame:
    """Bollinger bands: upper, middle and lower.

    Uses the population standard deviation (ddof=0), matching TradingView.
    pandas defaults to the sample deviation (ddof=1), which reads slightly wider.
    """
    _check_period(period)
    if period < 2:
        raise ValueError("Bollinger bands need a period of at least 2")
    if std_dev <= 0:
        raise ValueError("std_dev must be positive")

    middle = sma(series, period)
    deviation = series.rolling(window=period, min_periods=period).std(ddof=0)

    return pd.DataFrame(
        {
            "upper": middle + std_dev * deviation,
            "middle": middle,
            "lower": middle - std_dev * deviation,
        },
        index=series.index,
    )


def vwap(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    *,
    session: pd.Series | None = None,
) -> pd.Series:
    """Volume-weighted average price, reset each session.

    `session` labels each bar with its trading day; bars sharing a label
    accumulate together. Without it the whole series is treated as one session,
    which is only correct for a single day's bars.

    VWAP is meaningless on daily or weekly bars - there, it is just the bar's own
    typical price. The spec validator rejects that combination before we get here.
    """
    typical_price = (high + low + close) / 3.0
    priced_volume = typical_price * volume

    if session is None:
        cumulative_pv = priced_volume.cumsum()
        cumulative_volume = volume.cumsum()
    else:
        grouped = priced_volume.groupby(session)
        cumulative_pv = grouped.cumsum()
        cumulative_volume = volume.groupby(session).cumsum()

    # A session that has traded nothing yet has no VWAP - not a zero.
    result = cumulative_pv / cumulative_volume.replace(0, np.nan)
    return pd.Series(result.to_numpy(dtype="float64"), index=close.index, name="vwap")


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """The bar's full range, including any gap from the previous close.

    On a 24/7 perp, gaps are rarer than on an exchange that closes overnight,
    but they still appear around liquidation cascades - which is exactly when a
    volatility-scaled stop needs to widen.
    """
    previous_close = close.shift(1)
    spans = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    )
    return spans.max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Average true range, using Wilder's smoothing (Pine `ta.atr`).

    The usual way to place a perp stop: a fixed percentage stop is too tight in
    a volatile week and too loose in a quiet one, and on a leveraged position
    that difference decides whether the stop or the liquidation fires first.
    """
    _check_period(period)
    ranges = true_range(high, low, close)
    # Bar 0 has no previous close, so its true range is undefined rather than
    # the bar's own span; dropping it keeps the first average honest.
    smoothed = _rma(ranges.iloc[1:], period).reindex(close.index)
    return pd.Series(smoothed.to_numpy(dtype="float64"), index=close.index, name="atr")
