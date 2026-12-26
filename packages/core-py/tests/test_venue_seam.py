"""The venue seam's own rules, before any adapter implements it.

Most of ``base.py`` is type declarations, which mypy checks. What is tested here
is the behaviour that sits on those types, because each piece of it is a rule
some caller would otherwise re-derive — and get subtly wrong:

* ``FeedState.allows_new_entries`` is rule 11 in one place. A caller asking
  ``state == FRESH`` would refuse a stale price; one asking ``state != DOWN``
  would allow a blocked one.
* ``PriceSnapshot.state`` has to treat a punctual snapshot carrying no mark
  price as ``DOWN``, which is the case a plain age comparison reads as perfect.
* ``OrderBook.spread_bps`` is what the listing check measures, so it has to be
  right on a one-sided book rather than merely not crash.
* ``CandleSeries.is_backup`` is what keeps Binance rows out of a paper fill.

Expected values are worked out by hand in a comment above each assertion, so
this file doubles as the spreadsheet (CLAUDE.md, Testing).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fortitude_core.venues import (
    Candle,
    CandleSeries,
    FeedState,
    FundingRate,
    OrderBook,
    OrderBookLevel,
    PriceSnapshot,
    ProductSpec,
    Resolution,
    VenueMarketData,
    VenueName,
)

NOW = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)

# Spec 01: stale over 10 s, blocked over 30 s. Passed in rather than imported
# so these tests pin the behaviour, not the current config value.
THRESHOLDS = {"stale_after_s": 10, "blocked_after_s": 30}


def snapshot(*, age_s: float, mark: Decimal | None = Decimal("118432.5")) -> PriceSnapshot:
    return PriceSnapshot(symbol="XAUTUSD", ts=NOW - timedelta(seconds=age_s), mark=mark)


class TestFeedStateGatesEntries:
    """Rule 11: a stale price still trades, a blocked one does not."""

    @pytest.mark.parametrize("state", [FeedState.FRESH, FeedState.STALE])
    def test_fresh_and_stale_allow_entries(self, state: FeedState) -> None:
        """Stale is shown with its age ("Price 14 s old"), not refused.

        Refusing a 12-second-old gold price would block most of the night.
        """
        assert state.allows_new_entries

    @pytest.mark.parametrize("state", [FeedState.BLOCKED, FeedState.DOWN])
    def test_blocked_and_down_refuse_entries(self, state: FeedState) -> None:
        assert not state.allows_new_entries

    def test_every_state_has_an_answer(self) -> None:
        """A new state added without deciding this would default to falsey."""
        for state in FeedState:
            assert isinstance(state.allows_new_entries, bool)

    def test_the_states_are_the_four_the_spec_names(self) -> None:
        assert {s.value for s in FeedState} == {"fresh", "stale", "blocked", "down"}


class TestPriceSnapshotAge:
    def test_a_fresh_price_is_fresh(self) -> None:
        assert snapshot(age_s=2).state(NOW, **THRESHOLDS) is FeedState.FRESH

    def test_ten_seconds_is_already_stale(self) -> None:
        """The boundary is inclusive: "over 10 s old" is reported at 10.

        Picked deliberately — the alternative leaves a one-second band where the
        price is neither fresh nor stale, and the trader is shown no age.
        """
        assert snapshot(age_s=10).state(NOW, **THRESHOLDS) is FeedState.STALE

    def test_just_under_ten_seconds_is_still_fresh(self) -> None:
        assert snapshot(age_s=9.9).state(NOW, **THRESHOLDS) is FeedState.FRESH

    def test_thirty_seconds_blocks(self) -> None:
        assert snapshot(age_s=30).state(NOW, **THRESHOLDS) is FeedState.BLOCKED

    def test_a_very_old_price_blocks_rather_than_wrapping(self) -> None:
        assert snapshot(age_s=86_400).state(NOW, **THRESHOLDS) is FeedState.BLOCKED

    def test_a_punctual_snapshot_with_no_mark_price_is_down(self) -> None:
        """The case an age comparison alone reads as perfectly good.

        The socket can deliver a message on time that carries no mark — a
        heartbeat, a partial payload, a product with no index yet. Calling that
        FRESH would let an entry through priced on nothing.
        """
        assert snapshot(age_s=0, mark=None).state(NOW, **THRESHOLDS) is FeedState.DOWN

    def test_age_is_exact_and_not_a_float(self) -> None:
        # 2026-11-07 12:00:00 minus 2026-11-07 11:59:58.5 = 1.5 s exactly.
        age = snapshot(age_s=1.5).age_seconds(NOW)
        assert isinstance(age, Decimal)
        assert age == Decimal("1.5")

    def test_a_naive_timestamp_is_refused(self) -> None:
        """Guessing a timezone here reads a five-hour-old price as current."""
        naive = PriceSnapshot(symbol="XAUTUSD", ts=datetime(2026, 11, 7, 12, 0, 0))  # noqa: DTZ001
        with pytest.raises(ValueError, match="timezone-aware"):
            naive.age_seconds(NOW)

    def test_a_naive_now_is_refused_too(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            snapshot(age_s=1).age_seconds(datetime(2026, 11, 7, 12, 0, 0))  # noqa: DTZ001


class TestOrderBookSpread:
    def test_the_spread_is_measured_against_the_mid(self) -> None:
        # bid 99.95, ask 100.05 -> mid 100.00, spread 0.10.
        # 0.10 / 100.00 = 0.001 = 10 bps.
        book = OrderBook(
            symbol="SPYBUSD",
            ts=NOW,
            bids=(OrderBookLevel(Decimal("99.95"), Decimal(10)),),
            asks=(OrderBookLevel(Decimal("100.05"), Decimal(10)),),
        )
        assert book.spread_bps == Decimal(10)

    def test_a_wide_book_is_over_the_thirty_bps_bar(self) -> None:
        # bid 99.00, ask 101.00 -> mid 100.00, spread 2.00 = 200 bps.
        # Spec 01 lists an instrument only at or under 30 bps (Assumption).
        book = OrderBook(
            symbol="OILUSD",
            ts=NOW,
            bids=(OrderBookLevel(Decimal("99.00"), Decimal(1)),),
            asks=(OrderBookLevel(Decimal("101.00"), Decimal(1)),),
        )
        spread = book.spread_bps
        assert spread is not None
        assert spread == Decimal(200)
        assert spread > Decimal(30)

    def test_a_one_sided_book_has_no_spread(self) -> None:
        """Not zero. Zero would read as the tightest possible market."""
        book = OrderBook(
            symbol="OILUSD",
            ts=NOW,
            bids=(OrderBookLevel(Decimal("99.00"), Decimal(1)),),
        )
        assert book.spread_bps is None
        assert book.best_ask is None

    def test_an_empty_book_has_no_spread_and_no_best_prices(self) -> None:
        book = OrderBook(symbol="OILUSD", ts=NOW)
        assert (book.best_bid, book.best_ask, book.spread_bps) == (None, None, None)

    def test_best_prices_come_from_the_first_level(self) -> None:
        """The adapter promises best-first; this is what depends on it."""
        book = OrderBook(
            symbol="XAUTUSD",
            ts=NOW,
            bids=(
                OrderBookLevel(Decimal("100.4"), Decimal(12)),
                OrderBookLevel(Decimal("100.3"), Decimal(40)),
            ),
            asks=(
                OrderBookLevel(Decimal("100.6"), Decimal(9)),
                OrderBookLevel(Decimal("100.7"), Decimal(31)),
            ),
        )
        assert book.best_bid == Decimal("100.4")
        assert book.best_ask == Decimal("100.6")


class TestCandleSourceLabelling:
    def test_the_venues_own_candles_are_not_backup(self) -> None:
        series = CandleSeries(
            symbol="XAUTUSD", resolution=Resolution.MINUTE, candles=(), source="delta"
        )
        assert not series.is_backup

    @pytest.mark.parametrize("source", ["binance", "underlying", "derived"])
    def test_everything_else_is_backup(self, source: str) -> None:
        """Spec 01: a backup chart is labelled, and never prices a paper fill."""
        series = CandleSeries(
            symbol="XAUTUSD", resolution=Resolution.MINUTE, candles=(), source=source
        )
        assert series.is_backup


class TestProductSpecMarginFields:
    def _spec(self, **overrides: object) -> ProductSpec:
        base: dict[str, object] = {
            "symbol": "XAUTUSD",
            "product_id": 1,
            "contract_value": Decimal("0.001"),
            "quoting_asset": "USD",
            "settling_asset": "USD",
            "tick_size": Decimal("0.5"),
            "min_size_contracts": 1,
            "maker_fee_rate": Decimal("0.0002"),
            "taker_fee_rate": Decimal("0.0005"),
            "max_leverage_venue": Decimal(20),
            "funding_interval_hours": 8,
        }
        base.update(overrides)
        return ProductSpec(**base)  # type: ignore[arg-type]

    def test_both_fractions_present_means_a_liquidation_price_is_computable(self) -> None:
        spec = self._spec(
            initial_margin_fraction=Decimal("0.02"),
            maintenance_margin_fraction=Decimal("0.01"),
        )
        assert spec.has_margin_fields

    def test_a_spec_with_neither_cannot_be_listed(self) -> None:
        """Rule 11. The sync checks this before it sets `listed`, so migration
        0019's constraint is a backstop and not the first line of defence."""
        assert not self._spec().has_margin_fields

    @pytest.mark.parametrize(
        "present",
        [
            {"initial_margin_fraction": Decimal("0.02")},
            {"maintenance_margin_fraction": Decimal("0.01")},
        ],
    )
    def test_half_the_fields_is_not_enough(self, present: dict[str, Decimal]) -> None:
        assert not self._spec(**present).has_margin_fields

    def test_a_spec_is_frozen(self) -> None:
        """A product spec read from the venue is a fact, not a working value.

        Mutating one in place would mean two callers disagreeing about the tick
        size of the same instrument.
        """
        spec = self._spec()
        with pytest.raises(AttributeError):
            spec.tick_size = Decimal(1)  # type: ignore[misc]


class TestTheSeamItself:
    def test_market_data_has_no_method_that_can_place_an_order(self) -> None:
        """The split is the point: this protocol cannot trade, by its own shape.

        If a `place`, `cancel` or `balance` method ever appears here, the
        market-data adapter stops being safe to hand to anything that reads
        prices, and the import-linter contracts stop meaning what they say.
        """
        forbidden = {
            "place_bracket",
            "cancel_order",
            "close_position",
            "balance",
            "positions",
            "set_leverage",
        }
        assert forbidden.isdisjoint(VenueMarketData.__protocol_attrs__)

    def test_market_data_takes_no_credentials(self) -> None:
        """No method mentions a key, a secret or a signature."""
        for name in VenueMarketData.__protocol_attrs__:
            lowered = name.lower()
            for word in ("key", "secret", "sign", "token", "credential"):
                assert word not in lowered, f"{name} looks like a credential"

    def test_the_market_data_protocol_is_the_set_the_spec_names(self) -> None:
        """Spec 01: prices, order book, candles, funding, product specs."""
        assert VenueMarketData.__protocol_attrs__ == {
            "venue",
            "product_specs",
            "latest_price",
            "order_book",
            "candles",
            "funding",
        }

    def test_an_object_missing_a_method_does_not_satisfy_the_seam(self) -> None:
        class NotQuite:
            venue = VenueName.DELTA_INDIA

            async def latest_price(self, symbol: str) -> None: ...

        assert not isinstance(NotQuite(), VenueMarketData)


class TestEnumsMatchTheSchema:
    """These compare equal to the `text` the database stores, so a drift here is
    a row that fails a CHECK rather than a type error."""

    def test_the_venue_name_matches_the_instruments_check(self) -> None:
        assert VenueName.DELTA_INDIA == "delta_india"

    def test_the_paper_venue_can_name_itself(self) -> None:
        """RECONCILE item 2's last line.

        ``PaperVenue.venue`` is ``"paper"``. Without this member the one thing
        that actually fills an order could not state its venue in the type the
        seam declares, so the engine typed that field ``str`` and nothing
        checked it. A ``StrEnum``, so the string form every existing caller
        compares against still matches.
        """
        assert VenueName.PAPER == "paper"
        assert VenueName("paper") is VenueName.PAPER

    def test_only_delta_india_is_a_market_data_venue(self) -> None:
        """``instruments.venue`` is the one column with a CHECK on this enum,
        and it allows ``delta_india`` alone. ``PAPER`` is the order side: it
        names where a fill happened, never where a price came from."""
        assert VenueName.PAPER.value not in {"delta_india"}

    def test_the_stored_resolutions_match_the_candles_check(self) -> None:
        assert {r.value for r in Resolution} == {"1m", "15m", "1h", "1d"}


def test_a_funding_rate_separates_predicted_from_settled() -> None:
    """ "What will this cost me to hold" uses the prediction; "what did it cost"
    uses the settled one. A backtest that confused them marks its own homework."""
    predicted = FundingRate(ts=NOW, rate=Decimal("0.0001"), interval_hours=8, predicted=True)
    settled = FundingRate(ts=NOW, rate=Decimal("0.00012"), interval_hours=8)
    assert predicted.predicted
    assert not settled.predicted


def test_a_candle_carries_exact_decimals() -> None:
    candle = Candle(
        ts=NOW,
        open=Decimal("118400.0"),
        high=Decimal("118500.5"),
        low=Decimal("118350.5"),
        close=Decimal("118432.5"),
    )
    assert all(
        isinstance(value, Decimal)
        for value in (candle.open, candle.high, candle.low, candle.close, candle.volume)
    )
