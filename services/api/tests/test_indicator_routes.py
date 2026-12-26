"""``GET /v1/instruments/{symbol}/indicators``: the chart's series, from stored candles.

The values are checked against the indicator library's own golden fixture
(``packages/indicators-py/tests/golden/closes_30.json``), whose numbers came
from an independent exact-fraction implementation, not from the library. So
these tests prove the route serves the library's numbers bar for bar - not
merely that it calls something.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from api_helpers import World
from trader_helpers import trader

from fortitude_api.indicators import DEFAULT_NAMES
from fortitude_engine.trading.models import CandleBar, CandlesResult, TradeRefusal
from fortitude_indicators import INDICATOR_VERSION

D = Decimal
ROOT = Path(__file__).resolve().parents[3]
GOLDEN = json.loads(
    (ROOT / "packages" / "indicators-py" / "tests" / "golden" / "closes_30.json").read_text()
)
START = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)


def _bars(closes: list[str], step: timedelta, start: datetime = START) -> tuple[CandleBar, ...]:
    return tuple(
        CandleBar(start + step * i, D(c), D(c) + 1, D(c) - 1, D(c), D(10))
        for i, c in enumerate(closes)
    )


class FakeCandles:
    """Answers ``candles`` only, which is all the indicators route reads."""

    def __init__(self, bars: tuple[CandleBar, ...]) -> None:
        self.bars = bars
        self.asked: list[tuple[str, str, str]] = []
        self.refuse: TradeRefusal | None = None

    async def candles(
        self, user_id: UUID, symbol: str, interval: str, range_: str
    ) -> CandlesResult:
        if self.refuse is not None:
            raise self.refuse
        self.asked.append((symbol, interval, range_))
        bars = self.bars if symbol == "GOLD" else ()
        return CandlesResult(symbol, interval, range_, "ok" if bars else "no_data", bars)


async def _signed_in(world: World, bars: tuple[CandleBar, ...]) -> tuple[Any, FakeCandles]:
    client, _, _ = await trader(world)
    fake = FakeCandles(bars)
    world.ctx.trading = fake  # type: ignore[assignment]
    return client, fake


async def test_it_needs_a_signed_in_session(world: World) -> None:
    r = await world.client.get("/v1/instruments/GOLD/indicators")
    assert r.status_code == 401


async def test_simple_series_match_the_golden_fixture(world: World) -> None:
    client, _ = await _signed_in(world, _bars(GOLDEN["closes"], timedelta(days=1)))
    r = await client.get(
        "/v1/instruments/GOLD/indicators?interval=1d&range=3mo&names=sma5,ema5,rsi14"
    )
    assert r.status_code == 200
    b = r.json()
    assert b["indicator_version"] == INDICATOR_VERSION
    assert b["unavailable"] == []
    assert b["series"]["sma5"] == GOLDEN["sma5"]
    assert b["series"]["ema5"] == GOLDEN["ema5"]
    assert b["series"]["rsi14"] == GOLDEN["rsi14"]


async def test_macd_and_bollinger_match_the_golden_fixture(world: World) -> None:
    client, _ = await _signed_in(world, _bars(GOLDEN["closes"], timedelta(days=1)))
    names = ",".join(
        [
            "macd_5_10_4",
            "macd_signal_5_10_4",
            "macd_hist_5_10_4",
            "bb_upper_10_2",
            "bb_middle_10_2",
            "bb_lower_10_2",
        ]
    )
    b = (
        await client.get(f"/v1/instruments/GOLD/indicators?interval=1d&range=3mo&names={names}")
    ).json()
    m, bb = GOLDEN["macd_5_10_4"], GOLDEN["bollinger_10_2"]
    assert b["series"]["macd_5_10_4"] == m["macd"]
    assert b["series"]["macd_signal_5_10_4"] == m["signal"]
    assert b["series"]["macd_hist_5_10_4"] == m["histogram"]
    assert b["series"]["bb_upper_10_2"] == bb["upper"]
    assert b["series"]["bb_middle_10_2"] == bb["middle"]
    assert b["series"]["bb_lower_10_2"] == bb["lower"]


async def test_series_are_aligned_to_the_candles_route(world: World) -> None:
    closes = [str(2000 + (i * 7) % 23) for i in range(60)]
    client, fake = await _signed_in(world, _bars(closes, timedelta(hours=1)))
    candles = (await client.get("/v1/instruments/GOLD/candles?interval=1h&range=1mo")).json()
    b = (await client.get("/v1/instruments/GOLD/indicators?interval=1h&range=1mo")).json()
    # The same read, so the same bars.
    assert fake.asked == [("GOLD", "1h", "1mo"), ("GOLD", "1h", "1mo")]
    assert b["times"] == [c["time"] for c in candles["candles"]]
    assert sorted(b["series"]) == sorted(DEFAULT_NAMES)
    for name in DEFAULT_NAMES:
        assert len(b["series"][name]) == len(candles["candles"]), name
    # Not enough history is null, never a guess.
    assert b["series"]["sma20"][:19] == [None] * 19 and b["series"]["sma20"][19] is not None
    assert b["series"]["rsi14"][:14] == [None] * 14 and b["series"]["rsi14"][14] is not None
    assert b["series"]["macd"][:25] == [None] * 25 and b["series"]["macd"][25] is not None


async def test_sma20_by_hand(world: World) -> None:
    closes = [str(i) for i in range(1, 41)]
    client, _ = await _signed_in(world, _bars(closes, timedelta(days=1)))
    b = (
        await client.get("/v1/instruments/GOLD/indicators?interval=1d&range=3mo&names=sma20")
    ).json()
    # Bars 1..20 average to 10.5; each later bar moves it up by one.
    assert b["series"]["sma20"][19] == "10.5000000000"
    assert b["series"]["sma20"][39] == "30.5000000000"


async def test_vwap_is_null_for_a_day_the_window_opened_part_way_through(world: World) -> None:
    start = START + timedelta(hours=20)  # 20:00 UTC: four hours of that day, then a whole day
    client, _ = await _signed_in(world, _bars(["100"] * 30, timedelta(hours=1), start))
    b = (await client.get("/v1/instruments/GOLD/indicators?interval=1h&range=5d&names=vwap")).json()
    vw = b["series"]["vwap"]
    assert vw[:4] == [None] * 4
    # From 00:00 UTC it is the whole day's: typical price (101 + 99 + 100) / 3 = 100.
    assert vw[4:] == ["100.0000000000"] * 26


async def test_vwap_from_midnight_is_served_from_the_first_bar(world: World) -> None:
    client, _ = await _signed_in(world, _bars(["100"] * 5, timedelta(hours=1)))
    b = (await client.get("/v1/instruments/GOLD/indicators?interval=1h&range=5d&names=vwap")).json()
    assert b["series"]["vwap"] == ["100.0000000000"] * 5


async def test_a_name_that_names_nothing_is_unavailable_not_flat(world: World) -> None:
    client, _ = await _signed_in(world, _bars(GOLDEN["closes"], timedelta(days=1)))
    b = (
        await client.get(
            "/v1/instruments/GOLD/indicators?interval=1d&range=3mo&names=sma20,wobble,rsi1,macd_9_5_3,sma0"
        )
    ).json()
    assert list(b["series"]) == ["sma20"]
    assert b["unavailable"] == ["wobble", "rsi1", "macd_9_5_3", "sma0"]


async def test_no_candles_is_a_typed_empty_answer(world: World) -> None:
    client, _ = await _signed_in(world, _bars(GOLDEN["closes"], timedelta(days=1)))
    b = (await client.get("/v1/instruments/SILVER/indicators?names=sma20")).json()
    assert b["status"] == "no_data" and b["times"] == [] and b["series"] == {"sma20": []}


async def test_a_bad_interval_is_refused_and_engine_refusals_pass_through(world: World) -> None:
    client, fake = await _signed_in(world, ())
    assert (await client.get("/v1/instruments/GOLD/indicators?interval=2m")).status_code == 422
    fake.refuse = TradeRefusal(404, "UNKNOWN_SYMBOL", "That market is not available.")
    r = await client.get("/v1/instruments/NOPE/indicators")
    assert r.status_code == 404
