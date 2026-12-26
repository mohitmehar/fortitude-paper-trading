"""Golden tests for the indicator library (D7).

Two kinds of evidence, on purpose:

1. Small cases a person can check on paper (``test_*_by_hand``), each with the
   arithmetic in a comment.
2. A 30-bar fixture whose expected values were produced by an independent
   exact-fraction implementation (not this library) and committed as JSON in
   ``tests/golden``. A refactor that moves any digit fails here.

The golden values are compared to ten decimal places.

Two fixtures: ``closes_30.json`` for the indicators that take a close series,
and ``bars_30.json`` for ATR, which needs highs and lows. The second was built
the same way - Fractions throughout, rounded half to even at the end, and
nothing in the generator imports this library. Four of its bars gap clear of
the previous close, so an implementation that forgot the previous close
entirely would still fail.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fortitude_indicators import Bar, atr, bollinger, ema, macd, rsi, sma, vwap

GOLDEN = json.loads((Path(__file__).parent / "golden" / "closes_30.json").read_text())
CLOSES = [Decimal(x) for x in GOLDEN["closes"]]
Q = Decimal("0.0000000001")

BARS_GOLDEN = json.loads((Path(__file__).parent / "golden" / "bars_30.json").read_text())


def _bars(rows: list[dict[str, str]]) -> list[Bar]:
    """The fixture's rows as ``Bar``s.

    The timestamps are a day apart because ATR(14) on daily candles is what a
    trade card's default stop is measured in; ``atr`` never reads them, which
    is why they can be invented here and why it does not refuse a naive one the
    way ``vwap`` does.
    """
    return [
        Bar(
            datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=i),
            Decimal(row["open"]),
            Decimal(row["high"]),
            Decimal(row["low"]),
            Decimal(row["close"]),
        )
        for i, row in enumerate(rows)
    ]


ATR_BARS = _bars(BARS_GOLDEN["bars"])


def _check(actual: list[Decimal | None], expected: list[str | None]) -> None:
    assert len(actual) == len(expected)
    for i, (a, e) in enumerate(zip(actual, expected, strict=True)):
        if e is None:
            assert a is None, f"bar {i} should have no value yet"
        else:
            assert a is not None, f"bar {i} should have a value"
            assert a.quantize(Q) == Decimal(e), f"bar {i}: {a} != {e}"


def _d(*xs: int | str) -> list[Decimal]:
    return [Decimal(x) for x in xs]


def test_sma_by_hand() -> None:
    # (1+2+3)/3 = 2, (2+3+4)/3 = 3, ... a straight line averages to its middle.
    assert sma(_d(*range(1, 8)), 3) == [None, None, 2, 3, 4, 5, 6]


def test_ema_by_hand() -> None:
    # period 3: seed = (1+2+3)/3 = 2, alpha = 1/2.
    # 4: 2 + .5*(4-2) = 3. 5: 3 + .5*(5-3) = 4. 6: 5.
    assert ema(_d(1, 2, 3, 4, 5, 6), 3) == [None, None, 2, 3, 4, 5]


def test_rsi_by_hand() -> None:
    # period 2 on 10, 11, 10, 12: changes +1, -1, +2.
    # seed gain (1+0)/2 = .5, loss (0+1)/2 = .5 -> RS 1 -> RSI 50.
    # next: gain (.5*1+2)/2 = 1.25, loss (.5*1+0)/2 = .25 -> RS 5 -> 100-100/6.
    out = rsi(_d(10, 11, 10, 12), 2)
    assert out[:2] == [None, None]
    assert out[2] == 50
    assert out[3] is not None
    assert out[3].quantize(Q) == (Decimal(100) - Decimal(100) / 6).quantize(Q)


def test_rsi_is_100_with_no_losses() -> None:
    assert rsi(_d(1, 2, 3, 4, 5), 3)[3:] == [100, 100]


def test_macd_by_hand() -> None:
    # fast 2, slow 3 on a straight line 1..8. EMA2 sits half a step below the
    # line (x - 1/2), EMA3 a whole step below (x - 1), so the MACD line is a
    # constant 1/2 from the third bar. Its signal, seeded on the first two
    # defined values (bars 2 and 3), is 1/2 from bar 3, and the histogram is 0.
    half = Decimal("0.5")
    out = macd(_d(*range(1, 9)), 2, 3, 2)
    assert out.macd == [None, None, half, half, half, half, half, half]
    assert out.signal == [None, None, None, half, half, half, half, half]
    assert out.histogram[3:] == [0] * 5


def test_bollinger_by_hand() -> None:
    # 2, 4, 4, 4, 5, 5, 7, 9 is the textbook population sd = 2, mean 5.
    out = bollinger(_d(2, 4, 4, 4, 5, 5, 7, 9), 8, Decimal(2))
    assert out.middle[7] == 5
    assert out.upper[7] == 9
    assert out.lower[7] == 1
    assert out.upper[6] is None


def test_vwap_restarts_each_utc_day() -> None:
    def bar(day: int, hour: int, high: str, low: str, close: str, vol: str) -> Bar:
        return Bar(
            datetime(2026, 1, day, hour, tzinfo=UTC),
            Decimal(close),
            Decimal(high),
            Decimal(low),
            Decimal(close),
            Decimal(vol),
        )

    bars = [
        bar(1, 0, "12", "9", "9", "1"),  # typical 10
        bar(1, 1, "15", "12", "15", "3"),  # typical 14
        bar(2, 0, "30", "30", "30", "2"),  # new day
    ]
    # day 1: (10*1 + 14*3) / 4 = 13. day 2 starts again at its own typical price.
    assert vwap(bars) == [10, 13, 30]


def test_vwap_without_volume_is_none() -> None:
    bars = [Bar(datetime(2026, 1, 1, tzinfo=UTC), Decimal(1), Decimal(1), Decimal(1), Decimal(1))]
    assert vwap(bars) == [None]


def test_vwap_refuses_naive_timestamps() -> None:
    naive = datetime(2026, 1, 1)  # noqa: DTZ001 - the point of the test
    with pytest.raises(ValueError):
        vwap([Bar(naive, Decimal(1), Decimal(1), Decimal(1), Decimal(1), Decimal(1))])


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        sma([1.5, 2.5], 2)  # type: ignore[list-item]


def test_sma_golden() -> None:
    _check(sma(CLOSES, 5), GOLDEN["sma5"])


def test_ema_golden() -> None:
    _check(ema(CLOSES, 5), GOLDEN["ema5"])


def test_rsi_golden() -> None:
    _check(rsi(CLOSES, 14), GOLDEN["rsi14"])


def test_rsi_close_to_the_published_worked_example() -> None:
    # The classic 14-period worksheet on this series prints 70.53 for the first
    # value; the sheet rounds its averages, the exact figure is 70.46.
    first = rsi(CLOSES, 14)[14]
    assert first is not None
    assert abs(first - Decimal("70.53")) < Decimal("0.1")


def test_macd_golden() -> None:
    out = macd(CLOSES, 5, 10, 4)
    expected = GOLDEN["macd_5_10_4"]
    _check(out.macd, expected["macd"])
    _check(out.signal, expected["signal"])
    _check(out.histogram, expected["histogram"])


def test_bollinger_golden() -> None:
    out = bollinger(CLOSES, 10, Decimal(2))
    expected = GOLDEN["bollinger_10_2"]
    _check(out.upper, expected["upper"])
    _check(out.middle, expected["middle"])
    _check(out.lower, expected["lower"])


# ---------------------------------------------------------------------------
# ATR (RECONCILE item 1b). ATR(14) is the default stop distance on every trade
# card, so these are money-path tests.
# ---------------------------------------------------------------------------


def _bar(high: str, low: str, close: str, *, day: int = 1) -> Bar:
    return Bar(
        datetime(2026, 1, day, tzinfo=UTC),
        Decimal(close),
        Decimal(high),
        Decimal(low),
        Decimal(close),
    )


def test_atr_by_hand() -> None:
    # period 2 on three bars. The first has no previous close, so it has no
    # true range at all.
    #   bar 1: high 11, low 9, prev close 10 -> max(2, 1, 1) = 2
    #   bar 2: high 14, low 13, prev close 10 -> max(1, 4, 3) = 4  (gapped up)
    # seed at bar 2 = (2 + 4) / 2 = 3.
    bars = [
        _bar("10", "10", "10", day=1),
        _bar("11", "9", "10", day=2),
        _bar("14", "13", "13", day=3),
    ]
    assert atr(bars, 2) == [None, None, 3]


def test_atr_uses_the_widest_of_the_three_legs() -> None:
    """A gap is a true range even when the bar itself barely moved.

    This is the whole reason the previous close is in the formula: a bar that
    opened 5 away and traded in a 10-paisa range is a violent day, and an ATR
    that read only high - low would place a stop as if it were a quiet one.
    """
    bars = [
        _bar("100", "100", "100", day=1),
        _bar("105.1", "105", "105", day=2),  # range 0.1, gap 5.1 -> TR 5.1
        _bar("105.2", "105.1", "105.1", day=3),  # range 0.1, gap 0.2 -> TR 0.2
    ]
    # period 2, so the seed lands on the third bar: (5.1 + 0.2) / 2 = 2.65.
    # High minus low alone would have given (0.1 + 0.1) / 2 = 0.1, which is a
    # stop twenty-six times too tight.
    assert atr(bars, 2) == [None, None, Decimal("2.65")]


def test_atr_needs_one_more_bar_than_rsi_looks_like_it_should() -> None:
    """``period`` true ranges need ``period + 1`` bars, because the first has none.

    Pinned deliberately: this is the one place the library departs from Pine's
    ``ta.atr``, which takes high - low for the first bar and starts a bar
    earlier. See the docstring for why.
    """
    bars = [_bar(str(10 + i), str(9 + i), str(10 + i), day=i + 1) for i in range(14)]
    assert atr(bars, 14) == [None] * 14

    bars.append(_bar("24", "23", "24", day=15))
    out = atr(bars, 14)
    assert out[:14] == [None] * 14
    assert out[14] is not None


def test_atr_is_as_long_as_its_input() -> None:
    assert atr([], 14) == []
    assert atr([_bar("1", "1", "1")], 14) == [None]


def test_atr_refuses_floats() -> None:
    naive_bar = Bar(
        datetime(2026, 1, 1, tzinfo=UTC),
        Decimal(1),
        Decimal(2),
        Decimal(1),
        Decimal(1),
    )
    broken = Bar(naive_bar.ts, Decimal(1), 2.0, Decimal(1), Decimal(1))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        atr([naive_bar, broken], 2)


def test_atr_refuses_a_period_below_two() -> None:
    # Like rsi: a one-period Wilder average is just the true range, and asking
    # for it is far more likely to be a bug than a request.
    with pytest.raises(ValueError):
        atr([_bar("1", "1", "1")], 1)


def test_atr_refuses_a_bar_that_is_not_a_bar() -> None:
    with pytest.raises(ValueError):
        atr([_bar("9", "11", "10"), _bar("11", "9", "10")], 2)


def test_atr_golden() -> None:
    _check(atr(ATR_BARS, 14), BARS_GOLDEN["atr14"])


def test_atr_golden_on_a_short_period() -> None:
    """A second period over the same bars.

    One period can be matched by an implementation that happens to be right
    about the seed and wrong about the recursion, or the other way round; two
    cannot, because the seed lands in a different place.
    """
    _check(atr(ATR_BARS, 5), BARS_GOLDEN["atr5"])


def test_the_atr_fixture_is_not_trivial() -> None:
    """A guard on the golden tests above.

    If every true range were just high - low, or if the fixture had too few
    bars to exercise the recursion, both would pass while testing very little.
    """
    bars = BARS_GOLDEN["bars"]
    assert len(bars) == 30

    gapped = [
        i
        for i in range(1, len(bars))
        if Decimal(bars[i]["low"]) > Decimal(bars[i - 1]["close"])
        or Decimal(bars[i]["high"]) < Decimal(bars[i - 1]["close"])
    ]
    assert len(gapped) >= 4, f"no gaps, so the previous close is never the widest leg: {gapped}"

    for i, row in enumerate(bars):
        low, high = Decimal(row["low"]), Decimal(row["high"])
        assert low <= high, f"bar {i} has a high below its low"
        for field in ("open", "close"):
            assert low <= Decimal(row[field]) <= high, f"bar {i}'s {field} is outside its range"

    assert BARS_GOLDEN["atr14"][13] is None
    assert BARS_GOLDEN["atr14"][14] is not None
    defined = [v for v in BARS_GOLDEN["atr14"] if v is not None]
    assert len(defined) == 16
    assert len(set(defined)) == 16, "the fixture's ATR never moves, so the recursion is untested"


def test_the_true_ranges_in_the_fixture_are_what_atr_averages() -> None:
    """The fixture's own true ranges, checked against the definition.

    This is the step that makes the ATR goldens readable: the expected values
    are a Wilder average of this column, and the column is three subtractions
    a reader can do on paper.
    """
    bars = BARS_GOLDEN["bars"]
    expected = BARS_GOLDEN["true_range"]
    assert expected[0] is None, "the first bar has no previous close"
    for i in range(1, len(bars)):
        high, low = Decimal(bars[i]["high"]), Decimal(bars[i]["low"])
        previous_close = Decimal(bars[i - 1]["close"])
        widest = max(high - low, abs(high - previous_close), abs(low - previous_close))
        assert expected[i] is not None
        assert widest.quantize(Q) == Decimal(expected[i]), f"bar {i}"
