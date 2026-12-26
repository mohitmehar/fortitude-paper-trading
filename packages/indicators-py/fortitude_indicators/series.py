"""Indicator definitions.

Every function takes plain sequences of ``Decimal`` and returns a list the same
length as its input, with ``None`` for a bar that does not yet have enough
history. A rule treats ``None`` as "condition not met"; it never guesses.

There is no ``float`` anywhere in here. The same series on the same inputs gives
the same digits on every machine, which is what lets a backtest be rebuilt from
its trade list.

Where a convention is ambiguous we follow TradingView's ``ta.*`` functions,
because the chart is what a trader reads and believes:

- **SMA**: mean of the last ``period`` values.
- **EMA**: ``alpha = 2 / (period + 1)``, seeded with the SMA of the first
  ``period`` values.
- **RSI**: Wilder's smoothing (``ta.rma``, ``alpha = 1 / period``) seeded with
  the SMA of the first ``period`` changes. 100 when there are no losses.
- **MACD**: ``EMA(fast) - EMA(slow)``; the signal is an EMA of the MACD line,
  seeded with the SMA of its first ``signal`` defined values.
- **Bollinger**: middle is the SMA, bands are ``std_dev`` *population* standard
  deviations (divide by n, not n - 1) either side.
- **VWAP**: cumulative ``typical price * volume / volume`` from 00:00 UTC of each
  day, where typical price is ``(high + low + close) / 3``. Perps have no
  session, so the anchor is the UTC day.
- **ATR**: Wilder's smoothing of the true range, seeded with the SMA of the
  first ``period`` true ranges. The first bar has **no** true range, because a
  true range is measured against the previous close and there is not one yet —
  so the first value lands on bar ``period``, exactly as RSI's does. See
  :func:`atr`, which says why this differs from Pine's ``ta.atr`` by one bar.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Context, Decimal
from typing import Final, NamedTuple

__all__ = ["Bar", "Bollinger", "Macd", "atr", "bollinger", "ema", "macd", "rsi", "sma", "vwap"]

# 50 significant digits: far more than any price has, so rounding inside a chain
# of operations never reaches a digit anyone compares.
_CTX: Final = Context(prec=50)
_ZERO: Final = Decimal(0)
_ONE: Final = Decimal(1)
_HUNDRED: Final = Decimal(100)

Series = list[Decimal | None]


@dataclass(frozen=True, slots=True)
class Bar:
    """One candle. ``ts`` is the bar's open time, timezone-aware."""

    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = _ZERO


class Macd(NamedTuple):
    macd: Series
    signal: Series
    histogram: Series


class Bollinger(NamedTuple):
    upper: Series
    middle: Series
    lower: Series


def _check_period(period: int, minimum: int = 1) -> None:
    if not isinstance(period, int) or isinstance(period, bool) or period < minimum:
        raise ValueError(f"period must be an integer of at least {minimum}, got {period!r}")


def _check_decimals(values: Sequence[Decimal]) -> None:
    for value in values:
        if not isinstance(value, Decimal):
            raise TypeError(f"indicators take Decimal, not {type(value).__name__}")
        if not value.is_finite():
            raise ValueError("indicators refuse NaN and infinity")


def sma(values: Sequence[Decimal], period: int) -> Series:
    """Simple moving average."""
    _check_period(period)
    _check_decimals(values)
    out: Series = [None] * len(values)
    running = _ZERO
    for i, value in enumerate(values):
        running = _CTX.add(running, value)
        if i >= period:
            running = _CTX.subtract(running, values[i - period])
        if i >= period - 1:
            out[i] = _CTX.divide(running, Decimal(period))
    return out


def _recursive_average(values: Sequence[Decimal | None], period: int, alpha: Decimal) -> Series:
    """``previous + alpha * (value - previous)`` from an SMA seed.

    ``values`` may start with ``None`` (the MACD line has no value for its first
    ``slow - 1`` bars); the seed is the SMA of the first ``period`` *defined*
    values, and the output is aligned to the input.
    """
    out: Series = [None] * len(values)
    defined = [i for i, v in enumerate(values) if v is not None]
    if len(defined) < period:
        return out
    first = defined[0]
    if defined != list(range(first, first + len(defined))):
        raise ValueError("a series may only be undefined at its start")
    seed_end = first + period - 1
    total = _ZERO
    for i in range(first, seed_end + 1):
        value = values[i]
        assert value is not None
        total = _CTX.add(total, value)
    previous = _CTX.divide(total, Decimal(period))
    out[seed_end] = previous
    for i in range(seed_end + 1, len(values)):
        value = values[i]
        assert value is not None
        previous = _CTX.add(previous, _CTX.multiply(alpha, _CTX.subtract(value, previous)))
        out[i] = previous
    return out


def ema(values: Sequence[Decimal], period: int) -> Series:
    """Exponential moving average, seeded with the first SMA like Pine's ``ta.ema``."""
    _check_period(period)
    _check_decimals(values)
    alpha = _CTX.divide(Decimal(2), Decimal(period + 1))
    return _recursive_average(list(values), period, alpha)


def rsi(values: Sequence[Decimal], period: int = 14) -> Series:
    """Relative strength index, 0 to 100, with Wilder's smoothing."""
    _check_period(period, 2)
    _check_decimals(values)
    out: Series = [None] * len(values)
    if len(values) <= period:
        return out
    gains: Series = [None]
    losses: Series = [None]
    for i in range(1, len(values)):
        change = _CTX.subtract(values[i], values[i - 1])
        gains.append(change if change > 0 else _ZERO)
        losses.append(-change if change < 0 else _ZERO)
    alpha = _CTX.divide(_ONE, Decimal(period))
    avg_gain = _recursive_average(gains, period, alpha)
    avg_loss = _recursive_average(losses, period, alpha)
    for i in range(len(values)):
        gain, loss = avg_gain[i], avg_loss[i]
        if gain is None or loss is None:
            continue
        if loss == 0:
            # No losses at all is 100 by definition, and a flat stretch is shown
            # as 100 by TradingView too.
            out[i] = _HUNDRED
        else:
            rs = _CTX.divide(gain, loss)
            out[i] = _CTX.subtract(_HUNDRED, _CTX.divide(_HUNDRED, _CTX.add(_ONE, rs)))
    return out


def macd(values: Sequence[Decimal], fast: int = 12, slow: int = 26, signal: int = 9) -> Macd:
    """MACD line, its signal line and the histogram between them."""
    _check_period(fast)
    _check_period(slow)
    _check_period(signal)
    if fast >= slow:
        raise ValueError(f"fast ({fast}) must be shorter than slow ({slow})")
    fast_line = ema(values, fast)
    slow_line = ema(values, slow)
    line: Series = [
        None if f is None or s is None else _CTX.subtract(f, s)
        for f, s in zip(fast_line, slow_line, strict=True)
    ]
    alpha = _CTX.divide(Decimal(2), Decimal(signal + 1))
    signal_line = _recursive_average(line, signal, alpha)
    histogram: Series = [
        None if m is None or s is None else _CTX.subtract(m, s)
        for m, s in zip(line, signal_line, strict=True)
    ]
    return Macd(line, signal_line, histogram)


def bollinger(
    values: Sequence[Decimal], period: int = 20, std_dev: Decimal = Decimal(2)
) -> Bollinger:
    """Bollinger Bands with the population standard deviation."""
    _check_period(period, 2)
    if not isinstance(std_dev, Decimal) or std_dev <= 0:
        raise ValueError("std_dev must be a positive Decimal")
    middle = sma(values, period)
    upper: Series = [None] * len(values)
    lower: Series = [None] * len(values)
    for i, mean in enumerate(middle):
        if mean is None:
            continue
        window = values[i - period + 1 : i + 1]
        squares = _ZERO
        for v in window:
            squares = _CTX.add(squares, _CTX.power(_CTX.subtract(v, mean), 2))
        variance = _CTX.divide(squares, Decimal(period))
        width = _CTX.multiply(std_dev, _CTX.sqrt(variance))
        upper[i] = _CTX.add(mean, width)
        lower[i] = _CTX.subtract(mean, width)
    return Bollinger(upper, middle, lower)


def atr(bars: Sequence[Bar], period: int = 14) -> Series:
    """Average true range, with Wilder's smoothing.

    ATR(14) on daily candles is the default stop distance on every trade card
    (spec 04, T1), so this is a money-path function: the number it returns is
    how far away a stop is placed, and therefore — since a position is sized
    from the rupees he will lose divided by the stop distance — how many
    contracts he ends up holding. D7 is why it lives here and not in two
    places: a rule's ATR and a card's ATR that disagree would size the same
    trade differently, with nothing looking broken.

    The true range of a bar is the widest of three distances::

        high - low            how far it travelled
        |high - prev close|   how far it gapped up
        |low  - prev close|   how far it gapped down

    **The first bar has no true range, so the first value is at index
    ``period``.** A true range is measured against the previous close, and the
    first bar has not got one. That is the same shape as :func:`rsi`, whose
    first bar has no change — and this function is deliberately written to
    match it, because the two are the same Wilder average over a series that
    begins one bar late.

    It is also one bar later than Pine's ``ta.atr``, which takes ``high - low``
    for the first bar and so starts at ``period - 1``. Where this library's
    docstring says ambiguous conventions follow TradingView, this is the one
    place it does not, and the reason is worth more than the consistency:
    treating a lone bar's range as a true range invents a gap of zero against a
    close nobody knows. The cost is one bar of history at the very start of a
    series; the alternative is a first ATR that is quietly too small, on the
    figure a stop is placed from.

    Returns a list as long as ``bars``, with ``None`` where there is not enough
    history. ``Decimal`` only, like its siblings: a float stop distance is a
    float contract count.
    """
    _check_period(period, 2)
    _check_decimals([value for bar in bars for value in (bar.high, bar.low, bar.close)])
    for i, bar in enumerate(bars):
        if bar.high < bar.low:
            raise ValueError(f"bar {i} has a high below its low, so it has no true range")
    if not bars:
        # The loop below seeds `ranges` with the first bar's absent true range,
        # which would make the output one value longer than the input here.
        return []

    ranges: Series = [None]
    for i in range(1, len(bars)):
        bar = bars[i]
        previous_close = bars[i - 1].close
        ranges.append(
            max(
                _CTX.subtract(bar.high, bar.low),
                abs(_CTX.subtract(bar.high, previous_close)),
                abs(_CTX.subtract(bar.low, previous_close)),
            )
        )

    alpha = _CTX.divide(_ONE, Decimal(period))
    return _recursive_average(ranges, period, alpha)


def vwap(bars: Sequence[Bar]) -> Series:
    """Volume-weighted average price, restarting at 00:00 UTC each day.

    A bar before any volume has traded that day has no VWAP yet.
    """
    out: Series = [None] * len(bars)
    day: date | None = None
    cumulative_pv = _ZERO
    cumulative_v = _ZERO
    for i, bar in enumerate(bars):
        if bar.ts.tzinfo is None or bar.ts.utcoffset() is None:
            raise ValueError("bar timestamps must be timezone-aware")
        bar_day = bar.ts.astimezone(UTC).date()
        if bar_day != day:
            day = bar_day
            cumulative_pv = _ZERO
            cumulative_v = _ZERO
        typical = _CTX.divide(_CTX.add(_CTX.add(bar.high, bar.low), bar.close), Decimal(3))
        cumulative_pv = _CTX.add(cumulative_pv, _CTX.multiply(typical, bar.volume))
        cumulative_v = _CTX.add(cumulative_v, bar.volume)
        out[i] = _CTX.divide(cumulative_pv, cumulative_v) if cumulative_v > 0 else None
    return out
