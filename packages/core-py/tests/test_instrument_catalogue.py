"""The catalogue, the spread bar and the product sync, against the fake venue.

Spec 01's acceptance tests for this feature that land here:

* 4. "A spread above 30 bps unlists an instrument; below relists it."
* and, from the market-data feature: 4. "The spec sync loads fees, contract
  value, tick and minimum size for all 8; a renamed symbol fails it."

Everything runs against ``fortitude_core.testing.fake_venue``: CI never calls
the network, and none of these cases — a book that widened, a symbol that
vanished — can be provoked against a real venue on demand anyway.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from fortitude_core.instruments import (
    BETA_INSTRUMENTS,
    BY_SYMBOL,
    MAX_LEVERAGE,
    UnlistReason,
    contract_spec_from,
    listing_decision,
    plan_sync,
)
from fortitude_core.testing import FakeVenueMarketData, default_specs
from fortitude_core.venues.base import (
    MarketHoursProfile,
    OrderBook,
    OrderBookLevel,
    ProductSpec,
)

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)

# Config: SPREAD_CHECK_MAX_BPS (Assumption: 30).
MAX_SPREAD_BPS = 30


def book(symbol: str, bid: str, ask: str) -> OrderBook:
    return OrderBook(
        symbol=symbol,
        ts=NOW,
        bids=(OrderBookLevel(Decimal(bid), Decimal(10)),),
        asks=(OrderBookLevel(Decimal(ask), Decimal(10)),),
    )


def gold_spec(**overrides: object) -> ProductSpec:
    base = next(spec for spec in default_specs() if spec.symbol == "XAUTUSD")
    if not overrides:
        return base
    fields = {name: getattr(base, name) for name in ProductSpec.__dataclass_fields__}
    fields.update(overrides)
    return ProductSpec(**fields)  # type: ignore[arg-type]


class TestTheCatalogueItself:
    def test_there_are_eight(self) -> None:
        assert len(BETA_INSTRUMENTS) == 8

    def test_the_symbols_are_the_ones_the_spec_names(self) -> None:
        assert set(BY_SYMBOL) == {
            "XAUTUSD",
            "SLVONUSD",
            "OILUSD",
            "QQQBUSD",
            "SPYBUSD",
            "NVDABUSD",
            "TSLABUSD",
            "AAPLBUSD",
        }

    def test_no_display_name_mentions_the_venue(self) -> None:
        """Rule 9: never name Delta in user-facing copy. A display name is the
        most user-facing string in the schema."""
        for instrument in BETA_INSTRUMENTS:
            lowered = instrument.display_name.lower()
            assert "delta" not in lowered, instrument.symbol

    def test_no_display_name_says_perp_or_futures(self) -> None:
        """Spec 01's point: nobody has to know what a perpetual future is.

        "Silver (tracks the SLV silver fund)" is the spec's own example of how
        to say it instead.
        """
        for instrument in BETA_INSTRUMENTS:
            lowered = instrument.display_name.lower()
            for jargon in ("perp", "future", "swap", "contract"):
                assert jargon not in lowered, f"{instrument.symbol}: {jargon}"

    def test_a_display_name_is_the_short_word_and_the_fund_is_a_note(self) -> None:
        """User testing, 19 Nov: "Silver (tracks the SLV silver fund)" reached
        sentences and was lower-cased mid-sentence. The name is the word a
        person says; what it tracks is a separate note, never in the name."""
        assert BY_SYMBOL["SLVONUSD"].display_name == "Silver"
        assert BY_SYMBOL["SLVONUSD"].note == "Tracks the SLV silver fund"
        assert BY_SYMBOL["OILUSD"].display_name == "Oil"
        assert BY_SYMBOL["OILUSD"].note == "Tracks the USO oil fund"
        for instrument in BETA_INSTRUMENTS:
            assert "(" not in instrument.display_name, instrument.symbol
            assert "tracks" not in instrument.display_name.lower(), instrument.symbol
            assert instrument.unit, instrument.symbol
            for words in (instrument.note or "", instrument.unit):
                assert "delta" not in words.lower(), instrument.symbol

    def test_gold_trades_through_the_night_and_the_equities_do_not(self) -> None:
        """Gold tracks the metal; silver and oil track American funds, so they
        stop when the fund stops."""
        assert BY_SYMBOL["XAUTUSD"].market_hours_profile is MarketHoursProfile.GOLD_24X5
        for symbol in ("SLVONUSD", "OILUSD", "SPYBUSD", "AAPLBUSD"):
            assert BY_SYMBOL[symbol].market_hours_profile is MarketHoursProfile.US_EQUITY

    def test_every_instrument_names_its_underlying(self) -> None:
        """Needed by the Binance mapping: where Binance has no symbol, spec 01
        falls back to the underlying's daily series."""
        for instrument in BETA_INSTRUMENTS:
            assert instrument.underlying_symbol, instrument.symbol


class TestTheSpreadBar:
    """Spec 01 acceptance test 4: over 30 bps unlists, under relists."""

    def test_a_tight_book_lists(self) -> None:
        # bid 4119.80, ask 4120.20 -> mid 4120.00, spread 0.40.
        # 0.40 / 4120.00 x 10 000 = 0.97 bps.
        decision = listing_decision(
            gold_spec(), book("XAUTUSD", "4119.80", "4120.20"), max_spread_bps=MAX_SPREAD_BPS
        )
        assert decision.listed
        assert decision.reason is None
        assert decision.spread_bps is not None
        assert decision.spread_bps < Decimal(1)

    def test_a_wide_book_unlists_and_says_why(self) -> None:
        # bid 4100.00, ask 4140.00 -> mid 4120.00, spread 40.00.
        # 40.00 / 4120.00 x 10 000 = 97.09 bps, well over the bar.
        decision = listing_decision(
            gold_spec(), book("XAUTUSD", "4100.00", "4140.00"), max_spread_bps=MAX_SPREAD_BPS
        )
        assert not decision.listed
        assert decision.reason is UnlistReason.SPREAD_TOO_WIDE
        # The spread is still reported, because the admin screen shows it.
        assert decision.spread_bps is not None
        assert decision.spread_bps > Decimal(30)

    def test_exactly_at_the_bar_still_lists(self) -> None:
        """The bar is "at most 30 bps" (spec 01), so 30 passes.

        Pinned because an off-by-one here silently delists an instrument at the
        exact threshold, and nothing would say so.
        """
        # mid 1000, spread 3.00 -> 3.00 / 1000 x 10 000 = 30 bps exactly.
        decision = listing_decision(
            gold_spec(), book("XAUTUSD", "998.50", "1001.50"), max_spread_bps=MAX_SPREAD_BPS
        )
        assert decision.spread_bps == Decimal(30)
        assert decision.listed

    def test_a_hair_over_the_bar_does_not(self) -> None:
        # mid 1000, spread 3.10 -> 31 bps.
        decision = listing_decision(
            gold_spec(), book("XAUTUSD", "998.45", "1001.55"), max_spread_bps=MAX_SPREAD_BPS
        )
        assert decision.spread_bps == Decimal(31)
        assert not decision.listed

    def test_relisting_is_just_the_next_check(self) -> None:
        """ "below relists it" — there is no sticky state to clear.

        The decision is a pure function of the current book, which is what
        makes an hourly check enough.
        """
        wide = listing_decision(
            gold_spec(), book("XAUTUSD", "4100.00", "4140.00"), max_spread_bps=MAX_SPREAD_BPS
        )
        tight = listing_decision(
            gold_spec(), book("XAUTUSD", "4119.80", "4120.20"), max_spread_bps=MAX_SPREAD_BPS
        )
        assert not wide.listed
        assert tight.listed

    def test_a_one_sided_book_is_an_absent_market_not_a_wide_one(self) -> None:
        one_sided = OrderBook(
            symbol="XAUTUSD",
            ts=NOW,
            bids=(OrderBookLevel(Decimal("4119.80"), Decimal(10)),),
        )
        decision = listing_decision(gold_spec(), one_sided, max_spread_bps=MAX_SPREAD_BPS)
        assert not decision.listed
        assert decision.reason is UnlistReason.NO_TWO_SIDED_BOOK

    def test_no_book_at_all_does_not_list(self) -> None:
        decision = listing_decision(gold_spec(), None, max_spread_bps=MAX_SPREAD_BPS)
        assert not decision.listed
        assert decision.reason is UnlistReason.NO_TWO_SIDED_BOOK

    def test_a_product_with_no_margin_fields_cannot_list(self) -> None:
        """Rule 11, and 0019's constraint. Reported before the spread, so the
        log says the real reason instead of the insert failing."""
        decision = listing_decision(
            gold_spec(initial_margin_fraction=None, maintenance_margin_fraction=None),
            book("XAUTUSD", "4119.80", "4120.20"),
            max_spread_bps=MAX_SPREAD_BPS,
        )
        assert not decision.listed
        assert decision.reason is UnlistReason.MISSING_MARGIN_FIELDS

    def test_a_product_not_in_the_catalogue_cannot_list(self) -> None:
        """The venue lists hundreds of products. Eight are ours."""
        decision = listing_decision(
            gold_spec(symbol="BTCUSD"),
            book("BTCUSD", "100000", "100001"),
            max_spread_bps=MAX_SPREAD_BPS,
        )
        assert not decision.listed
        assert decision.reason is UnlistReason.NOT_IN_THE_CATALOGUE

    def test_the_bar_comes_from_config_not_a_literal(self) -> None:
        """The number is marked (Assumption) in spec 01, so it has to move."""
        wide_book = book("XAUTUSD", "998.45", "1001.55")  # 31 bps
        assert not listing_decision(gold_spec(), wide_book, max_spread_bps=30).listed
        assert listing_decision(gold_spec(), wide_book, max_spread_bps=50).listed


class TestTheProductSync:
    def test_all_eight_load_with_their_specs(self) -> None:
        """Spec 01 acceptance test 4: fees, contract value, tick and minimum
        size for all 8."""
        plan = plan_sync(default_specs())
        assert plan.ok
        assert plan.failure is None
        assert len(plan.specs) == 8

        for symbol, spec in plan.specs.items():
            assert spec.contract_value > 0, symbol
            assert spec.tick_size > 0, symbol
            assert spec.min_size_contracts >= 1, symbol
            assert spec.taker_fee_rate > 0, symbol
            assert spec.maker_fee_rate > 0, symbol
            assert spec.max_leverage_venue >= 1, symbol
            assert spec.funding_interval_hours > 0, symbol

    def test_a_renamed_symbol_fails_the_sync(self) -> None:
        """Spec 01's edge state: "sync fails; old specs kept".

        Refusing is the whole behaviour. Adopting XAUT2USD would list an
        instrument whose contract value, fees and margin nobody has looked at.
        """
        feed = FakeVenueMarketData()
        feed.rename("XAUTUSD", "XAUT2USD")

        plan = plan_sync(asyncio.run(feed.product_specs()))

        assert not plan.ok
        assert plan.missing == ("XAUTUSD",)
        assert plan.unexpected == ("XAUT2USD",)
        failure = plan.failure
        assert failure is not None
        assert "XAUTUSD" in failure
        assert "XAUT2USD" in failure
        assert "Existing specs kept" in failure

    def test_a_delisted_symbol_fails_it_too(self) -> None:
        feed = FakeVenueMarketData()
        feed.drop("OILUSD")

        plan = plan_sync(asyncio.run(feed.product_specs()))

        assert not plan.ok
        assert plan.missing == ("OILUSD",)
        # Nothing new arrived, so there is nothing to report as unexpected.
        assert plan.unexpected == ()

    def test_a_failed_sync_applies_nothing_even_for_the_symbols_it_found(self) -> None:
        """Partial application is how the catalogue reaches a state nobody
        designed: seven instruments fresh, one stale, and no record of which."""
        feed = FakeVenueMarketData()
        feed.drop("OILUSD")
        plan = plan_sync(asyncio.run(feed.product_specs()))
        assert not plan.ok
        # The caller must look at `ok` — `specs` still holds what was found, so
        # that the log can say what it was, but the plan says do not apply it.
        assert "XAUTUSD" in plan.specs

    def test_extra_venue_products_are_ignored_when_nothing_is_missing(self) -> None:
        """The venue lists hundreds. An unrecognised one is only evidence when
        it arrives alongside a disappearance."""
        extra = [*default_specs(), gold_spec(symbol="BTCUSD", product_id=27)]
        plan = plan_sync(extra)
        assert plan.ok
        assert plan.unexpected == ()
        assert "BTCUSD" not in plan.specs

    def test_the_expected_list_can_be_overridden_from_config(self) -> None:
        """BETA_SYMBOLS is marked [confirm]: the owner may need to fix a symbol
        without a release."""
        plan = plan_sync(default_specs(), expected=["XAUTUSD", "OILUSD"])
        assert plan.ok
        assert set(plan.specs) == {"XAUTUSD", "OILUSD"}


class TestTheBridgeToTheSizingMaths:
    def test_the_venues_leverage_cap_is_clamped_to_five(self) -> None:
        """The one safety rule in this module rather than plumbing.

        The fake venue publishes 20x. Rule 2 says 5x, and a venue cannot widen
        the product's ceiling by publishing a bigger number.
        """
        spec = contract_spec_from(gold_spec())
        assert spec.max_leverage == MAX_LEVERAGE
        assert Decimal(5) == MAX_LEVERAGE

    def test_a_venue_cap_below_five_wins(self) -> None:
        """It is a minimum of the two, not a constant: an instrument the venue
        only allows 3x on must not be offered at 5x."""
        spec = contract_spec_from(gold_spec(max_leverage_venue=Decimal(3)))
        assert spec.max_leverage == Decimal(3)

    def test_the_specs_travel_across_unchanged(self) -> None:
        product = gold_spec()
        spec = contract_spec_from(product)
        assert spec.symbol == product.symbol
        assert spec.contract_value == product.contract_value
        assert spec.tick_size == product.tick_size
        assert spec.min_size_contracts == product.min_size_contracts
        assert spec.taker_fee_rate == product.taker_fee_rate
        assert spec.funding_interval_hours == product.funding_interval_hours
        assert spec.initial_margin_fraction == product.initial_margin_fraction
        assert spec.maintenance_margin_fraction == product.maintenance_margin_fraction

    def test_the_funding_rate_has_to_be_supplied(self) -> None:
        """It is not in the product payload — it comes from ``funding_rates``.

        Zero is the default because a golden test wants no funding, and the
        catalogue is what supplies the real rate. A default of zero in
        *production* would understate the cost of a long hold, which is why
        this is stated rather than assumed.
        """
        assert contract_spec_from(gold_spec()).funding_rate == Decimal(0)
        with_rate = contract_spec_from(gold_spec(), funding_rate=Decimal("0.0001"))
        assert with_rate.funding_rate == Decimal("0.0001")


@pytest.mark.parametrize("instrument", BETA_INSTRUMENTS, ids=lambda i: i.symbol)
def test_every_instrument_sizes_a_position_end_to_end(instrument: object) -> None:
    """The catalogue, the product specs and the maths, joined up.

    Not a golden table — ``test_contracts.py`` is that. This asserts the three
    modules fit together for all eight, which a table of hand-computed numbers
    does not: it could pass while ``contract_spec_from`` dropped a field.
    """
    from fortitude_core.contracts import Side, size_for_loss

    symbol = instrument.symbol  # type: ignore[attr-defined]
    product = next(spec for spec in default_specs() if spec.symbol == symbol)
    spec = contract_spec_from(product, funding_rate=Decimal("0.0001"))

    # Rs 5,000 at risk, not Rs 500. Oil's contract value is 1, so a 1% stop on
    # a $1,000 entry risks about Rs 882 per contract and Rs 500 would buy none
    # — a correct BELOW_MIN_SIZE, and not what this test is about.
    budget_paise = 500_000
    entry = Decimal(1_000)
    sized = size_for_loss(
        spec, Side.LONG, entry, entry * Decimal("0.99"), budget_paise, Decimal("88.25")
    )

    assert sized.ok, f"{symbol}: {sized.refusal}"
    assert sized.contracts >= 1
    assert sized.loss_at_stop_paise <= budget_paise + 99
    assert sized.leverage == MAX_LEVERAGE
