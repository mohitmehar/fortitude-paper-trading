"""Perpetual trading costs.

Every expected number is worked out by hand in the comment above it, so this
file doubles as the spreadsheet a result is checked against. Amounts are in the
margin currency, normally USDT.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from fortitude_engine.costs.perps import (
    DEFAULT_RATE_CARDS,
    FeeSchedule,
    FillCost,
    Liquidity,
    OrderSide,
    PositionSide,
    TaxSettings,
    Venue,
    all_cards_verified,
    apply_slippage,
    fill_cost,
    funding_payment,
    round_trip_cost,
    total_funding,
)

CARD = DEFAULT_RATE_CARDS[Venue.DELTA]
TEN_K = Decimal(10_000)


def d(value: str) -> Decimal:
    return Decimal(value)


class TestFills:
    def test_taker_fee_with_gst(self) -> None:
        # notional 10,000 x 5 bps          = 5.00
        # GST 18% of 5.00                  = 0.90
        # TDS off by default               = 0
        # total                            = 5.90
        cost = fill_cost(notional=TEN_K, liquidity=Liquidity.TAKER, card=CARD)

        assert cost.fee == d("5")
        assert cost.gst == d("0.9")
        assert cost.tds == 0
        assert cost.total == d("5.9")

    def test_maker_is_cheaper_than_taker(self) -> None:
        maker = fill_cost(notional=TEN_K, liquidity=Liquidity.MAKER, card=CARD)
        taker = fill_cost(notional=TEN_K, liquidity=Liquidity.TAKER, card=CARD)

        # 2 bps -> 2.00 fee, 0.36 GST
        assert maker.fee == d("2")
        assert maker.gst == d("0.36")
        assert maker.total < taker.total

    def test_a_maker_rebate_collects_no_gst(self) -> None:
        """There is no service tax to collect on money paid out to the trader."""
        rebate = replace(CARD, fees=FeeSchedule(maker_bps=d("-1"), taker_bps=d("5")))
        cost = fill_cost(notional=TEN_K, liquidity=Liquidity.MAKER, card=rebate)

        assert cost.fee == d("-1")
        assert cost.gst == 0
        assert cost.total == d("-1")

    def test_every_number_rebuilds_the_total(self) -> None:
        cost = fill_cost(notional=TEN_K, liquidity=Liquidity.TAKER, card=CARD)
        items = cost.as_dict()
        rebuilt = sum(Decimal(items[k]) for k in ("fee", "gst", "tds"))
        assert rebuilt == Decimal(items["total"])

    def test_negative_notional_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="negative"):
            fill_cost(notional=Decimal(-1), liquidity=Liquidity.TAKER, card=CARD)


class TestTds:
    """1% of notional dwarfs a 5 bps fee, which is why the question matters."""

    def test_tds_is_off_by_default(self) -> None:
        assert CARD.tax.apply_tds is False
        assert fill_cost(notional=TEN_K, liquidity=Liquidity.TAKER, card=CARD).tds == 0

    def test_turning_it_on_dominates_everything_else(self) -> None:
        taxed = replace(CARD, tax=TaxSettings(apply_tds=True))
        cost = fill_cost(notional=TEN_K, liquidity=Liquidity.TAKER, card=taxed)

        # 1% of 10,000 = 100, against a 5.00 fee: twenty times the trading cost.
        assert cost.tds == d("100")
        assert cost.tds > cost.fee * 10


class TestFunding:
    def test_a_positive_rate_charges_the_long_and_pays_the_short(self) -> None:
        # 10,000 x 0.0001 = 1.00 per settlement
        assert funding_payment(notional=TEN_K, rate=d("0.0001"), side=PositionSide.LONG) == d("1")
        assert funding_payment(notional=TEN_K, rate=d("0.0001"), side=PositionSide.SHORT) == d("-1")

    def test_a_negative_rate_flips_who_pays(self) -> None:
        assert funding_payment(notional=TEN_K, rate=d("-0.0001"), side=PositionSide.LONG) == d("-1")

    def test_it_walks_the_real_sequence_of_rates(self) -> None:
        """Not an average: the periods a strategy holds are rarely average ones."""
        rates = [d("0.0001"), d("0.0003"), d("-0.0002")]
        # (1 + 3 - 2) = 2.00 for a long
        assert total_funding(notional=TEN_K, rates=rates, side=PositionSide.LONG) == d("2")

    def test_no_settlements_costs_nothing(self) -> None:
        assert total_funding(notional=TEN_K, rates=[], side=PositionSide.LONG) == 0


class TestRoundTrip:
    def test_itemises_both_fills_and_the_funding_between(self) -> None:
        # entry  10,000 taker -> 5.000 fee + 0.900 GST = 5.900
        # exit   10,200 taker -> 5.100 fee + 0.918 GST = 6.018
        # funding 3 settlements x 1.00                 = 3.000
        # total                                        = 14.918
        trip = round_trip_cost(
            entry_notional=TEN_K,
            exit_notional=Decimal(10_200),
            entry_liquidity=Liquidity.TAKER,
            exit_liquidity=Liquidity.TAKER,
            funding_rates=[d("0.0001")] * 3,
            side=PositionSide.LONG,
            card=CARD,
        )

        assert trip.entry.total == d("5.9")
        assert trip.exit.total == d("6.018")
        assert trip.funding == d("3")
        assert trip.total == d("14.918")

    def test_funding_dominates_a_position_held_for_a_week(self) -> None:
        """The point of modelling funding at all.

        A week is 21 eight-hourly settlements. At 0.05% each that is 105 on a
        10,000 position, against about 12 of fees - nearly nine tenths of the
        cost of the trade, and invisible to a model built for equities.
        """
        trip = round_trip_cost(
            entry_notional=TEN_K,
            exit_notional=TEN_K,
            entry_liquidity=Liquidity.TAKER,
            exit_liquidity=Liquidity.TAKER,
            funding_rates=[d("0.0005")] * 21,
            side=PositionSide.LONG,
            card=CARD,
        )

        assert trip.funding == d("105")
        assert trip.funding_share > d("0.89")

    def test_a_short_can_be_paid_to_hold(self) -> None:
        trip = round_trip_cost(
            entry_notional=TEN_K,
            exit_notional=TEN_K,
            entry_liquidity=Liquidity.MAKER,
            exit_liquidity=Liquidity.MAKER,
            funding_rates=[d("0.0005")] * 21,
            side=PositionSide.SHORT,
            card=CARD,
        )
        # Funding received outweighs the fees, so the round trip costs less
        # than nothing before any price move.
        assert trip.funding == d("-105")
        assert trip.total < 0


class TestSlippage:
    def test_buys_fill_higher_and_sells_lower(self) -> None:
        assert apply_slippage(Decimal(100), side=OrderSide.BUY, slippage_bps=5) == d("100.05")
        assert apply_slippage(Decimal(100), side=OrderSide.SELL, slippage_bps=5) == d("99.95")

    def test_zero_slippage_leaves_the_price_alone(self) -> None:
        assert apply_slippage(Decimal(100), side=OrderSide.BUY, slippage_bps=0) == Decimal(100)

    def test_negative_slippage_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="negative"):
            apply_slippage(Decimal(100), side=OrderSide.BUY, slippage_bps=-5)


class TestRateCards:
    def test_every_venue_has_a_card(self) -> None:
        assert set(DEFAULT_RATE_CARDS) == {Venue.OTHER, Venue.DELTA, Venue.MOCHA}

    def test_cards_are_dated_and_admit_they_are_unverified(self) -> None:
        """Guards against placeholder rates quietly becoming folklore."""
        for card in DEFAULT_RATE_CARDS.values():
            assert card.effective_from.year >= 2026
            assert card.verified is False
            assert "nverified" in card.source_note

        assert all_cards_verified() is False


class TestFillCostShape:
    def test_total_is_derived_not_stored(self) -> None:
        cost = FillCost(notional=TEN_K, fee=d("5"), gst=d("0.9"), tds=Decimal(0))
        assert cost.total == d("5.9")
