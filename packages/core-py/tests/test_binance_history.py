"""The Binance loader and the agreement check that gates everything it loads.

Spec 01's acceptance tests for this feature:

1. history loads for every mapped instrument with no gap over 5 minutes, or the
   gaps are listed (the gate - ``TestLiveHistory``, marked network);
2. a re-run loads nothing twice; the agreement check passes a fixture pair and
   FAILS A SHIFTED ONE;
3. ``get_candles(allow_backup=False)`` never returns Binance rows;
4. a planted Binance import in ``fortitude_engine.paper`` fails import-linter
   (``tests/guards/``).

Test 2's second half is the one that matters most and is easiest to get wrong.
A shifted series — same shape, wrong level — has a correlation near 1.0, so a
check that looked only at correlation would approve a different instrument.
That is why the bar is two-sided, and why there is a test for each half
approving what the other rejects.

No network in `make test`: the loader runs through ``httpx.MockTransport``, over
invented responses in ``fixtures/venue/sample/``. ``TestLiveHistory`` is marked
``network`` and is spec 01's gates.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest

from fortitude_core.venues.base import Candle, CandleSeries, Resolution
from fortitude_core.venues.binance import (
    BINANCE_SYMBOL_MAP,
    BinanceHistory,
    BinanceMapping,
    BinanceMarket,
    HistorySource,
    backup_mappings,
    check_agreement,
    mapping_for,
)
from fortitude_core.venues.binance.history import (
    AGREEMENT_MAX_MEDIAN_GAP_BPS,
    AGREEMENT_MIN_CORRELATION,
    MAX_BARS_PER_REQUEST,
    BinanceHistoryError,
    already_loaded,
    history_window,
    labelled,
)
from fortitude_core.venues.delta.market_data import DeltaMarketData

START = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def series(
    closes: list[str],
    *,
    source: str = "delta",
    step_minutes: int = 15,
    skip: set[int] | None = None,
) -> CandleSeries:
    """A candle series from a list of closing prices.

    ``skip`` drops bars by index, to build the misaligned series that
    ``check_agreement`` has to pair by timestamp rather than by position.
    """
    skip = skip or set()
    candles = tuple(
        Candle(
            ts=START + timedelta(minutes=step_minutes * i),
            open=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
        )
        for i, close in enumerate(closes)
        if i not in skip
    )
    return CandleSeries(
        symbol="XAUTUSD", resolution=Resolution.QUARTER_HOUR, candles=candles, source=source
    )


# A 30-bar gold walk, built from its 15-minute returns in basis points rather
# than typed as prices.
#
# The returns are what the agreement check actually compares, so stating them
# directly is the honest way to build the fixture — and the magnitudes matter.
# An earlier version of this file used a walk whose 15-minute moves were about
# 3 bps, and a backup series a couple of bps away from it correlated at 0.92:
# the noise was the same size as the signal. Real 15-minute gold moves are tens
# of basis points, which is what makes a few bps of venue-to-venue difference
# the small term it is supposed to be.
VENUE_MOVES_BPS = [
    25,
    -18,
    31,
    12,
    -27,
    40,
    9,
    -33,
    22,
    15,
    -11,
    28,
    -24,
    36,
    7,
    -19,
    30,
    -14,
    21,
    44,
    -29,
    17,
    10,
    -38,
    26,
    13,
    -22,
    35,
    -16,
    23,
]

# The backup's own difference, in basis points, applied to the level. A couple
# of basis points, cycling: a different book on the same metal.
BACKUP_OFFSETS_BPS = [1, -2, 0, 2, -1]

OPENING_PRICE = Decimal("4120.0")


def _walk(moves_bps: list[int]) -> list[str]:
    closes = [OPENING_PRICE]
    for move in moves_bps:
        closes.append(closes[-1] * (Decimal(1) + Decimal(move) / Decimal(10_000)))
    return [str(close) for close in closes[: len(moves_bps)]]


def _offset(closes: list[str], offsets_bps: list[int]) -> list[str]:
    return [
        str(
            Decimal(close)
            * (Decimal(1) + Decimal(offsets_bps[i % len(offsets_bps)]) / Decimal(10_000))
        )
        for i, close in enumerate(closes)
    ]


VENUE_CLOSES = _walk(VENUE_MOVES_BPS)
BACKUP_CLOSES = _offset(VENUE_CLOSES, BACKUP_OFFSETS_BPS)


class TestTheSymbolMap:
    def test_every_instrument_has_a_mapping(self) -> None:
        assert len(BINANCE_SYMBOL_MAP) == 8

    def test_gold_and_oil_have_a_binance_symbol(self) -> None:
        """Gold on spot, oil on futures. The remaining six track US equities.

        Oil was added on 14 Nov 2026 and is the one row here that was measured
        rather than assumed: `CLUSDT` correlates 0.980 with the venue's OILUSD
        on daily returns over the 44 days they overlap. It is here because the
        venue gives oil 44 daily bars and the leverage ladder asks about 90, so
        it was the only instrument that could not answer at all.
        """
        with_binance = [
            mapping for mapping in BINANCE_SYMBOL_MAP if mapping.source is HistorySource.BINANCE
        ]
        assert {m.symbol: m.binance_symbol for m in with_binance} == {
            "XAUTUSD": "XAUTUSDT",
            "OILUSD": "CLUSDT",
        }
        assert {m.symbol for m in backup_mappings()} == {"XAUTUSD", "OILUSD"}

    def test_oil_is_on_the_futures_host_and_gold_on_spot(self) -> None:
        """The distinction that hid oil: CLUSDT is not in the spot catalogue."""
        assert mapping_for("OILUSD") is not None
        assert mapping_for("OILUSD").market is BinanceMarket.FUTURES  # type: ignore[union-attr]
        assert mapping_for("XAUTUSD").market is BinanceMarket.SPOT  # type: ignore[union-attr]

    def test_golds_daily_history_comes_from_the_deeper_gold_token(self) -> None:
        """ADR 0009: XAUT's daily history starts 2026-03-26, no longer than the
        venue's own; Paxos gold's starts 2020-08-28 on the same spot host. The
        like-for-like symbol stays XAUT for everything that compares levels."""
        gold = mapping_for("XAUTUSD")
        assert gold is not None
        assert (gold.binance_symbol, gold.daily_history_symbol) == ("XAUTUSDT", "PAXGUSDT")
        assert gold.desk_history and gold.market is BinanceMarket.SPOT
        oil = mapping_for("OILUSD")
        assert oil is not None and oil.daily_history_symbol is None and not oil.desk_history

    def test_a_daily_history_symbol_needs_a_binance_mapping(self) -> None:
        with pytest.raises(ValueError, match="needs a Binance mapping"):
            BinanceMapping("SLVONUSD", HistorySource.UNDERLYING, "SLV", daily_history_symbol="X")

    def test_oils_backup_may_never_be_shown_because_its_levels_do_not_track(self) -> None:
        """WTI near 87.66 against the venue's oil near 144.70 - about 60% apart.

        The returns correlate; the prices do not. So oil's row may feed a
        scale-free count and may never be a chart, a mark or a fill, and the
        dataclass refuses to let it be marked otherwise.
        """
        oil = mapping_for("OILUSD")
        assert oil is not None
        assert not oil.levels_track
        assert oil.licence_tag == "internal"

    def test_a_series_whose_levels_do_not_track_cannot_be_displayable(self) -> None:
        with pytest.raises(ValueError, match="wrong by the level gap"):
            BinanceMapping(
                "X",
                HistorySource.BINANCE,
                "X",
                binance_symbol="XUSDT",
                licence_tag="displayable",
                levels_track=False,
            )

    def test_a_market_without_a_binance_symbol_is_refused(self) -> None:
        with pytest.raises(ValueError, match="only meaningful for a Binance symbol"):
            BinanceMapping("X", HistorySource.UNDERLYING, "X", market=BinanceMarket.FUTURES)

    def test_the_rest_fall_back_to_the_underlying(self) -> None:
        """Spec 01's edge state: "No Binance symbol -> daily history from the
        underlying only; flagged"."""
        for mapping in BINANCE_SYMBOL_MAP:
            if mapping.source is HistorySource.UNDERLYING:
                assert mapping.binance_symbol is None, mapping.symbol
                assert mapping.underlying_symbol, mapping.symbol
                # The flag Module 7 reads to say "daily-only backtest" instead
                # of silently running a minute strategy on daily bars.
                assert not mapping.minute_candles, mapping.symbol

    def test_minute_candles_only_come_from_binance(self) -> None:
        with pytest.raises(ValueError, match="daily-only"):
            BinanceMapping("X", HistorySource.UNDERLYING, "X", minute_candles=True)

    def test_a_binance_source_must_name_its_symbol(self) -> None:
        with pytest.raises(ValueError, match="no symbol is given"):
            BinanceMapping("X", HistorySource.BINANCE, "X")

    def test_an_underlying_source_must_not_carry_one(self) -> None:
        """ "Read by nothing and believed by someone" is the failure mode."""
        with pytest.raises(ValueError, match="believed by someone"):
            BinanceMapping("X", HistorySource.UNDERLYING, "X", binance_symbol="XUSDT")

    def test_an_unmapped_symbol_returns_none_rather_than_raising(self) -> None:
        """An instrument with no history is a real state the caller flags."""
        assert mapping_for("BTCUSD") is None
        assert mapping_for("XAUTUSD") is not None

    def test_the_underlying_only_series_are_tagged_internal(self) -> None:
        """``internal`` never reaches a screen (licence_tag, migration 0007)."""
        for mapping in BINANCE_SYMBOL_MAP:
            if mapping.source is HistorySource.UNDERLYING:
                assert mapping.licence_tag == "internal", mapping.symbol


class TestTheAgreementCheck:
    def test_two_close_series_agree(self) -> None:
        """Spec 01 test 2: "the agreement check passes a fixture pair"."""
        result = check_agreement(series(VENUE_CLOSES), series(BACKUP_CLOSES, source="binance"))

        assert result.passed, result.reason
        assert result.correlation is not None
        assert result.correlation >= AGREEMENT_MIN_CORRELATION
        assert result.median_gap_bps is not None
        assert result.median_gap_bps <= AGREEMENT_MAX_MEDIAN_GAP_BPS
        assert result.compared_points == 30
        assert result.reason is None

    def test_a_shifted_series_fails_despite_a_perfect_correlation(self) -> None:
        """Spec 01 test 2: "and fails a shifted one". The important one.

        A 3% offset on every bar leaves the correlation of returns at almost
        exactly 1.0 — the shape is identical — while the level is wrong by 300
        bps. A one-sided check would approve a different instrument here.
        """
        shifted = [str(Decimal(close) * Decimal("1.03")) for close in VENUE_CLOSES]
        result = check_agreement(series(VENUE_CLOSES), series(shifted, source="binance"))

        assert not result.passed
        # Correlation is near-perfect, which is the trap.
        assert result.correlation is not None
        assert result.correlation > Decimal("0.99")
        # And the gap is around 300 bps, which is what catches it.
        assert result.median_gap_bps is not None
        assert result.median_gap_bps > Decimal(290)
        assert result.reason is not None
        assert "median gap" in result.reason

    def test_a_noisy_series_fails_despite_sitting_at_the_right_level(self) -> None:
        """The other half of the two-sided bar.

        Alternating 20 bps either side of the venue's price keeps the median gap
        at about 20 bps — comfortably inside the 50 bps bar — while wrecking the
        correlation of returns, because the alternation is as large as the moves
        themselves. The right level, pure noise. Gap alone would approve it.
        """
        noisy = _offset(VENUE_CLOSES, [20, -20])
        result = check_agreement(series(VENUE_CLOSES), series(noisy, source="binance"))

        assert not result.passed
        assert result.median_gap_bps is not None
        assert result.median_gap_bps < AGREEMENT_MAX_MEDIAN_GAP_BPS
        assert result.correlation is not None
        assert result.correlation < AGREEMENT_MIN_CORRELATION
        assert result.reason is not None
        assert "correlation" in result.reason

    def test_both_measures_are_reported_either_way(self) -> None:
        """The admin screen shows them, and the two failures need different
        responses: 0.94 correlation is noise, 300 bps is a different
        instrument."""
        shifted = [str(Decimal(close) * Decimal("1.03")) for close in VENUE_CLOSES]
        for backup in (BACKUP_CLOSES, shifted):
            result = check_agreement(series(VENUE_CLOSES), series(backup, source="binance"))
            assert result.correlation is not None
            assert result.median_gap_bps is not None

    def test_series_are_paired_by_timestamp_not_by_position(self) -> None:
        """Two series over one window can have different gaps in them.

        Comparing index by index would align a 10:00 bar with a 10:15 one and
        report a disagreement that is really a misalignment — and would do it
        for a series that is perfectly good.
        """
        # Drop three bars from the middle of the backup series.
        gappy = series(BACKUP_CLOSES, source="binance", skip={5, 6, 7})
        result = check_agreement(series(VENUE_CLOSES), gappy)

        assert result.compared_points == 27
        assert result.passed, result.reason

    def test_too_few_overlapping_bars_is_not_an_approval(self) -> None:
        """A correlation over four points means nothing, and the default is
        "not used"."""
        result = check_agreement(
            series(VENUE_CLOSES[:4]), series(BACKUP_CLOSES[:4], source="binance")
        )
        assert not result.passed
        assert result.correlation is None
        assert result.reason is not None
        assert "overlapping bars" in result.reason

    def test_no_overlap_at_all_fails_cleanly(self) -> None:
        backup = CandleSeries(
            symbol="XAUTUSD",
            resolution=Resolution.QUARTER_HOUR,
            candles=tuple(
                Candle(
                    ts=START + timedelta(days=30, minutes=15 * i),
                    open=Decimal(close),
                    high=Decimal(close),
                    low=Decimal(close),
                    close=Decimal(close),
                )
                for i, close in enumerate(BACKUP_CLOSES)
            ),
            source="binance",
        )
        result = check_agreement(series(VENUE_CLOSES), backup)
        assert not result.passed
        assert result.compared_points == 0

    def test_a_flat_series_has_no_correlation_rather_than_zero(self) -> None:
        """A venue halt or a stablecoin. Zero variance means undefined, and
        reporting 0.0 would say "failed the bar" when the truth is "there was
        nothing to compare"."""
        flat = ["4120.0"] * 30
        result = check_agreement(series(VENUE_CLOSES), series(flat, source="binance"))

        assert not result.passed
        assert result.correlation is None
        assert result.reason is not None
        assert "never moves" in result.reason

    def test_the_bars_come_from_config(self) -> None:
        """Both are marked (Assumption) in spec 01, so both have to move."""
        shifted = [str(Decimal(close) * Decimal("1.03")) for close in VENUE_CLOSES]
        strict = check_agreement(series(VENUE_CLOSES), series(shifted, source="binance"))
        assert not strict.passed

        lenient = check_agreement(
            series(VENUE_CLOSES),
            series(shifted, source="binance"),
            max_median_gap_bps=Decimal(500),
        )
        assert lenient.passed

    def test_everything_reported_is_a_decimal(self) -> None:
        result = check_agreement(series(VENUE_CLOSES), series(BACKUP_CLOSES, source="binance"))
        assert isinstance(result.correlation, Decimal)
        assert isinstance(result.median_gap_bps, Decimal)


class TestBackupNeverPricesAFill:
    def test_allow_backup_false_refuses_binance_rows(self) -> None:
        """Spec 01 acceptance test 3."""
        backup = series(BACKUP_CLOSES, source="binance")
        assert labelled(backup, allow_backup=False) is None
        assert labelled(backup, allow_backup=True) is backup

    def test_the_venues_own_candles_pass_either_way(self) -> None:
        own = series(VENUE_CLOSES)
        assert labelled(own, allow_backup=False) is own
        assert labelled(own, allow_backup=True) is own

    def test_refusing_returns_none_not_an_empty_series(self) -> None:
        """So a caller cannot mistake "refused" for "no data in that window" —
        one means fall back to something else, the other means the market was
        quiet."""
        refused = labelled(series(BACKUP_CLOSES, source="binance"), allow_backup=False)
        assert refused is None

    def test_the_underlying_source_is_backup_too(self) -> None:
        """Daily bars from SLV are not the venue's silver perp either."""
        underlying = series(BACKUP_CLOSES, source="underlying")
        assert underlying.is_backup
        assert labelled(underlying, allow_backup=False) is None


class TestTheLoader:
    KLINES: ClassVar[list[list[object]]] = [
        [1794052800000, "4120.0", "4121.0", "4119.0", "4120.5", "1280", 1794052859999],
        [1794052920000, "4120.5", "4121.5", "4120.0", "4120.8", "1410", 1794052979999],
        [1794052860000, "4120.5", "4121.5", "4120.2", "4120.5", "1735", 1794052919999],
    ]

    def loader(self, body: object, *, status: int = 200) -> BinanceHistory:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status, json=body)

        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="https://binance.test"
        )
        return BinanceHistory(client)

    async def test_klines_parse_and_sort(self) -> None:
        """Binance klines are positional arrays, and the fixture is scrambled."""
        got = await self.loader(self.KLINES).candles(
            "XAUTUSDT", Resolution.MINUTE, START, START + timedelta(minutes=5)
        )
        stamps = [candle.ts for candle in got.candles]
        assert stamps == sorted(stamps)
        assert got.candles[0].close == Decimal("4120.5")
        assert got.candles[0].volume == Decimal("1280")

    async def test_the_source_is_labelled_binance(self) -> None:
        """Which is what makes `is_backup` true and keeps it out of a fill."""
        got = await self.loader(self.KLINES).candles(
            "XAUTUSDT", Resolution.MINUTE, START, START + timedelta(minutes=5)
        )
        assert got.source == "binance"
        assert got.is_backup

    async def test_milliseconds_not_microseconds(self) -> None:
        """Binance sends milliseconds; the venue sends microseconds. Mixing them
        up puts the history 1000x into the future, which reads as empty."""
        got = await self.loader(self.KLINES).candles(
            "XAUTUSDT", Resolution.MINUTE, START, START + timedelta(minutes=5)
        )
        assert got.candles[0].ts == datetime(2026, 11, 7, 12, 0, tzinfo=UTC)

    async def test_a_short_row_is_refused(self) -> None:
        with pytest.raises(BinanceHistoryError, match="6\\+ element array"):
            await self.loader([[1794052800000, "4120.0"]]).candles(
                "XAUTUSDT", Resolution.MINUTE, START, START + timedelta(minutes=5)
            )

    async def test_a_non_list_body_is_refused(self) -> None:
        with pytest.raises(BinanceHistoryError, match="did not return a list"):
            await self.loader({"code": -1121, "msg": "Invalid symbol."}).candles(
                "NOPEUSDT", Resolution.MINUTE, START, START + timedelta(minutes=5)
            )

    async def test_a_non_200_is_refused(self) -> None:
        with pytest.raises(BinanceHistoryError, match="418"):
            await self.loader([], status=418).candles(
                "XAUTUSDT", Resolution.MINUTE, START, START + timedelta(minutes=5)
            )


class TestLoadingWindowsAndReRuns:
    def test_minute_history_reaches_back_one_hundred_and_eighty_days(self) -> None:
        start, end = history_window(
            now=START, resolution=Resolution.MINUTE, days_1m=180, years_1d=3
        )
        assert end == START
        assert (end - start).days == 180

    def test_daily_history_reaches_back_three_years(self) -> None:
        start, end = history_window(now=START, resolution=Resolution.DAY, days_1m=180, years_1d=3)
        assert (end - start).days == 365 * 3

    def test_the_window_comes_from_config(self) -> None:
        start, _end = history_window(
            now=START, resolution=Resolution.MINUTE, days_1m=30, years_1d=1
        )
        assert (START - start).days == 30

    def test_a_re_run_loads_nothing_twice(self) -> None:
        """Spec 01 acceptance test 2, first half."""
        candles = series(VENUE_CLOSES).candles
        existing = [candle.ts for candle in candles[:20]]

        fresh = already_loaded(existing, candles)

        assert len(fresh) == 10
        assert all(candle.ts not in set(existing) for candle in fresh)

    def test_a_second_re_run_loads_nothing_at_all(self) -> None:
        candles = series(VENUE_CLOSES).candles
        assert already_loaded([candle.ts for candle in candles], candles) == []

    def test_a_first_run_loads_everything(self) -> None:
        candles = series(VENUE_CLOSES).candles
        assert len(already_loaded([], candles)) == len(candles)


def test_binance_caps_a_request_at_a_thousand_bars() -> None:
    """Paging is the caller's job; this is the number it needs."""
    assert MAX_BARS_PER_REQUEST == 1_000


# ---------------------------------------------------------------------------
# Against sample responses in Binance's shape
# ---------------------------------------------------------------------------

SAMPLE = Path(__file__).parent / "fixtures" / "venue" / "sample"


def sample(name: str) -> Any:
    return json.loads((SAMPLE / name).read_text(encoding="utf-8"))


def binance_over(name: str, *, status: int = 200) -> BinanceHistory:
    body = (SAMPLE / name).read_bytes()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(status, content=body)),
        base_url="https://binance.test",
    )
    return BinanceHistory(client)


def window_of(rows: list[list[Any]]) -> tuple[datetime, datetime]:
    first = datetime.fromtimestamp(rows[0][0] / 1000, tz=UTC)
    last = datetime.fromtimestamp(rows[-1][0] / 1000, tz=UTC)
    return first, last


class TestSampleKlines:
    async def test_a_kline_array_parses(self) -> None:
        rows = sample("binance_klines_xautusdt_1m.json")
        start, last = window_of(rows)
        series = await binance_over("binance_klines_xautusdt_1m.json").candles(
            "XAUTUSDT", Resolution.MINUTE, start, last + timedelta(minutes=1)
        )
        first = series.candles[0]
        assert series.source == "binance"
        assert series.is_backup
        assert len(series.candles) == len(rows)
        assert first.ts == start
        assert first.open == Decimal(rows[0][1])
        assert first.close == Decimal(rows[0][4])
        assert first.volume == Decimal(rows[0][5])
        assert first.low <= first.open <= first.high

    async def test_the_kline_row_is_twelve_elements_and_prices_are_strings(self) -> None:
        """Verified shape. The parser reads the first six by index."""
        row = sample("binance_klines_xautusdt_1m.json")[0]
        assert len(row) == 12
        assert isinstance(row[0], int)
        assert all(isinstance(value, str) for value in row[1:6])

    async def test_a_bar_opening_exactly_at_end_is_dropped(self) -> None:
        """Discrepancy with the docstring, which promised [start, end). Binance's
        endTime is inclusive of a bar's open time, so the bar that opens at `end`
        comes back unless the adapter drops it."""
        rows = sample("binance_klines_xautusdt_1m.json")
        start, last = window_of(rows)
        series = await binance_over("binance_klines_xautusdt_1m.json").candles(
            "XAUTUSDT", Resolution.MINUTE, start, last
        )
        assert series.candles[-1].ts < last
        assert len(series.candles) == len(rows) - 1

    async def test_daily_bars_open_at_midnight_utc(self) -> None:
        rows = sample("binance_klines_xautusdt_1d.json")
        start, last = window_of(rows)
        series = await binance_over("binance_klines_xautusdt_1d.json").candles(
            "XAUTUSDT", Resolution.DAY, start, last + timedelta(days=1)
        )
        assert all(candle.ts.hour == 0 and candle.ts.minute == 0 for candle in series.candles)

    async def test_an_unknown_symbol_is_an_error_not_an_empty_series(self) -> None:
        body = sample("binance_klines_unknown_symbol.json")
        assert body["code"] == -1121
        feed = binance_over("binance_klines_unknown_symbol.json", status=400)
        with pytest.raises(BinanceHistoryError, match="400"):
            await feed.candles("NOPEUSDT", Resolution.MINUTE, START, START + timedelta(hours=1))


_TOKENISED_STOCKS = ("NVDABUSDT", "TSLABUSDT", "QQQBUSDT", "SPYBUSDT", "AAPLBUSDT")


class TestTheMapAgainstBinancesList:
    def test_the_mapped_gold_symbol_is_real_and_trading(self) -> None:
        mapping = mapping_for("XAUTUSD")
        assert mapping is not None
        assert mapping.binance_symbol == "XAUTUSDT"
        info = sample("binance_exchangeinfo_xautusdt.json")["symbols"][0]
        assert info["symbol"] == mapping.binance_symbol
        assert info["status"] == "TRADING"
        assert info["quoteAsset"] == "USDT"

    def test_binance_does_list_five_tokenised_us_stocks_but_none_is_adopted(self) -> None:
        """OPEN-QUESTIONS Q24. ADR 0006 said Binance lists no equities; it does
        (NVDAB, TSLAB, QQQB, SPYB, AAPLB against USDT), with a few months of
        history. Whether to use them is the owner's call, so the map is
        unchanged: seven of the eight still have no Binance symbol, and nothing
        but gold may carry a displayable licence tag."""
        for symbol in _TOKENISED_STOCKS:
            first = sample(f"binance_first_day_{symbol.lower()}.json")
            assert len(first) == 1, symbol
        # Oil joined on 14 Nov 2026 and the five equities did not. The
        # difference is not preference: oil could not answer the 90-day stop
        # question at all on the venue's 44 bars, and each of the five already
        # has 220+ of its own. So oil is a gap being closed and they would be a
        # substitution, which stays the owner's call (Q24).
        adopted = [m for m in BINANCE_SYMBOL_MAP if m.binance_symbol]
        assert sorted(m.symbol for m in adopted) == ["OILUSD", "XAUTUSD"]
        assert not [m for m in BINANCE_SYMBOL_MAP if m.binance_symbol in set(_TOKENISED_STOCKS)]
        # Gold is the only displayable row, oil included: its levels do not
        # track the venue's, so it may never be drawn (R16, rule 10).
        assert [m.symbol for m in BINANCE_SYMBOL_MAP if m.licence_tag == "displayable"] == [
            "XAUTUSD"
        ]

    def test_binance_history_is_months_not_the_three_years_the_spec_asks_for(self) -> None:
        earliest = datetime.fromtimestamp(
            sample("binance_first_day_xautusdt.json")[0][0] / 1000, tz=UTC
        )
        assert datetime.now(UTC) - earliest < timedelta(days=3 * 365)


# ---------------------------------------------------------------------------
# The live gates (pytest -m network)
# ---------------------------------------------------------------------------


@pytest.fixture
async def binance() -> AsyncIterator[BinanceHistory]:
    async with httpx.AsyncClient(
        base_url="https://api.binance.com",
        timeout=httpx.Timeout(20.0),
        headers={"user-agent": "fortitude-network-tests/1"},
    ) as client:
        yield BinanceHistory(client)


@pytest.fixture
async def binance_futures() -> AsyncIterator[BinanceHistory]:
    """The USD-M futures host. Oil lives here and nowhere else.

    A second fixture rather than a parameter on the first, because the whole
    lesson of ADR 0006's correction is that these are two catalogues: asking
    the spot host for ``CLUSDT`` returns a 400, not an empty series, and a test
    that silently used the wrong one is how oil was recorded as unavailable.
    """
    async with httpx.AsyncClient(
        base_url="https://fapi.binance.com",
        timeout=httpx.Timeout(20.0),
        headers={"user-agent": "fortitude-network-tests/1"},
    ) as client:
        yield BinanceHistory(client, path="/fapi/v1/klines")


def _live_history(spot: BinanceHistory, futures: BinanceHistory) -> Any:
    """The right client for a mapping's host."""

    def pick(mapping: BinanceMapping) -> BinanceHistory:
        return futures if mapping.market is BinanceMarket.FUTURES else spot

    return pick


@pytest.mark.network
class TestLiveHistory:
    async def test_minute_history_loads_with_no_gap_over_five_minutes(
        self, binance: BinanceHistory, binance_futures: BinanceHistory
    ) -> None:
        """Spec 01's gate, for the mappings that claim minute candles.

        Only gold does. Oil is mapped for its **daily** bars and nothing else -
        `minute_candles=False` - so asking this of it would be asking for a
        promise the map does not make. The window is the last 16 hours of
        1-minute bars (Binance omits a minute with no trades, so a gap would
        show here).
        """
        pick = _live_history(binance, binance_futures)
        end = datetime.now(UTC)
        checked = []
        for mapping in BINANCE_SYMBOL_MAP:
            if mapping.binance_symbol is None or not mapping.minute_candles:
                continue
            series = await pick(mapping).candles(
                mapping.binance_symbol, Resolution.MINUTE, end - timedelta(hours=16), end
            )
            assert len(series.candles) > 900, mapping.symbol
            gaps = [
                (earlier.ts, later.ts)
                for earlier, later in pairwise(series.candles)
                if later.ts - earlier.ts > timedelta(minutes=5)
            ]
            assert gaps == [], f"{mapping.symbol} has gaps over 5 minutes: {gaps}"
            checked.append(mapping.symbol)
        assert checked == ["XAUTUSD"]

    async def test_daily_history_loads_for_every_mapped_instrument(
        self, binance: BinanceHistory, binance_futures: BinanceHistory
    ) -> None:
        """Every mapped instrument has enough daily bars to answer the 90-day question.

        This is the gate oil was added for. Measured 14 Nov 2026: CLUSDT had 228
        daily bars from 2026-04-01, against the venue's 44 - so 90 is answerable
        from the backup and was not answerable without it.
        """
        pick = _live_history(binance, binance_futures)
        end = datetime.now(UTC) + timedelta(days=1)
        for mapping in BINANCE_SYMBOL_MAP:
            if mapping.binance_symbol is None:
                continue
            series = await pick(mapping).candles(
                mapping.binance_symbol, Resolution.DAY, end - timedelta(days=400), end
            )
            assert len(series.candles) >= 90, (
                f"{mapping.symbol} ({mapping.binance_symbol}) has only "
                f"{len(series.candles)} daily bars, which cannot answer a 90-day question"
            )

    async def test_the_backup_agrees_with_the_venue_at_fifteen_minutes(
        self, binance: BinanceHistory
    ) -> None:
        """The agreement check on real data: XAUTUSDT against the venue's
        XAUTUSD over a week of 15-minute bars (measured 2026-11-13: correlation
        0.994, median gap about 9 bps)."""
        end = datetime.now(UTC).replace(second=0, microsecond=0)
        start = end - timedelta(days=7)
        async with httpx.AsyncClient(
            base_url="https://api.india.delta.exchange", timeout=httpx.Timeout(20.0)
        ) as client:
            venue = await DeltaMarketData(client).candles(
                "XAUTUSD", Resolution.QUARTER_HOUR, start, end
            )
        backup = await binance.candles("XAUTUSDT", Resolution.QUARTER_HOUR, start, end)
        result = check_agreement(venue, backup)
        assert result.passed, result.reason
        assert result.compared_points > 500

    async def test_the_end_of_the_range_is_exclusive_on_the_real_endpoint(
        self, binance: BinanceHistory
    ) -> None:
        end = (datetime.now(UTC) - timedelta(minutes=10)).replace(second=0, microsecond=0)
        series = await binance.candles(
            "XAUTUSDT", Resolution.MINUTE, end - timedelta(minutes=30), end
        )
        assert all(candle.ts < end for candle in series.candles)
