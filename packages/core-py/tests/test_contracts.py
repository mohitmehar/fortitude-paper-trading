"""Rupee contract maths: the golden table and the rules around it. (Spec 01, K1.)

Spec 01's acceptance tests for this feature are:

1. a golden table for all 8 instruments matching a hand-checked sheet to the
   paisa;
2. the loss at the stop within 5% of an independent calculation, fees included;
3. ``market_status`` (``test_market_hours.py``);
4. the spread bar listing and unlisting (``test_instrument_catalogue.py``).

This file is 1 and 2. Every expected number below is worked out longhand in the
comment above it, so the file doubles as the hand-checked sheet — that is the
point of the exercise, not decoration. One case is fully shown; the other seven
follow the identical arithmetic and are tabulated.

**(Assumption) the eight specs are plausible, not read from the venue.** There
are no credentials in this environment and the IP is not whitelisted, so the
product payload has not been seen. Contract values, prices and fees here are
stand-ins of the right order of magnitude. What the table pins is the
*arithmetic* — that it is exact, that both fees are counted, that GST applies to
the fee and not the notional, and that the two roundings point opposite ways.
When the real specs arrive the inputs change and every expected value is
recomputed by the same longhand.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_core.contracts import (
    GST_ON_FEES_BPS_DEFAULT,
    ContractSpec,
    Side,
    Sizing,
    SizingRefusal,
    size_for_loss,
)
from fortitude_core.money import paise_to_rupees

# Rupees per dollar. From `fx_rates`; a fixed value here so the table is stable.
FX = Decimal("88.25")

# Rs 500, the figure the trader names. Spec 01's worked example.
BUDGET_PAISE = 50_000

TAKER = Decimal("0.0005")
MAKER = Decimal("0.0002")


def spec(
    symbol: str,
    contract_value: str,
    *,
    taker: Decimal = TAKER,
    min_size: int = 1,
    funding_rate: str = "0",
    funding_interval_hours: int = 8,
    max_leverage: str = "5",
) -> ContractSpec:
    return ContractSpec(
        symbol=symbol,
        contract_value=Decimal(contract_value),
        tick_size=Decimal("0.01"),
        min_size_contracts=min_size,
        taker_fee_rate=taker,
        maker_fee_rate=MAKER,
        max_leverage=Decimal(max_leverage),
        funding_rate=Decimal(funding_rate),
        funding_interval_hours=funding_interval_hours,
    )


class TestTheWorkedExampleLonghand:
    """One case in full, so the formula is checkable without running it.

    XAUTUSD (gold), long, Rs 500 at risk, entry 4120.00, stop 4078.80 (a 1%
    stop), contract value 0.001, taker fee 5 bps, GST 18%, FX 88.25, no funding.

    Per contract, in dollars:

        price move      |4120.00 - 4078.80| x 0.001       = 0.0412
        entry notional  4120.00 x 0.001                   = 4.12
        entry fee       4.12 x 0.0005 x 1.18              = 0.0024308
        exit notional   4078.80 x 0.001                   = 4.0788
        exit fee        4.0788 x 0.0005 x 1.18            = 0.002406492
        ----------------------------------------------------------------
        total                                             = 0.046037292

    In rupees: 0.046037292 x 88.25 = 4.0627905189 per contract.

        contracts   floor(500 / 4.0627905189) = floor(123.0656...) = 123
        loss        123 x 4.0627905189        = 499.72323... rupees
        rounded UP to the whole rupee          = Rs 500 = 50 000 paise

    The last step is the one that matters: 499.72 rounds to 500, not 499. "Most
    you can lose" is never smaller than the truth.
    """

    GOLD = spec("XAUTUSD", "0.001")
    ENTRY = Decimal("4120.00")
    STOP = Decimal("4078.80")

    @pytest.fixture
    def sized(self) -> Sizing:
        return size_for_loss(self.GOLD, Side.LONG, self.ENTRY, self.STOP, BUDGET_PAISE, FX)

    def test_the_contract_count(self, sized: Sizing) -> None:
        # floor(500 / 4.0627905189) = floor(123.0656) = 123
        assert sized.contracts == 123

    def test_the_loss_he_agrees_to(self, sized: Sizing) -> None:
        # 123 x 4.0627905189 = 499.7232338... -> ceil to Rs 500
        assert sized.loss_at_stop_paise == 50_000

    def test_the_loss_per_contract_to_the_paise(self, sized: Sizing) -> None:
        # 4.0627905189 rupees = 406.27905 paise -> ceil to 407
        assert sized.loss_per_contract_paise == 407

    def test_the_price_move_alone(self, sized: Sizing) -> None:
        # 0.0412 x 88.25 = 3.63590 rupees per contract
        # 123 x 3.63590 = 447.2157 rupees = 44 721.57 paise -> ceil to 44 722
        assert sized.price_loss_paise == 44_722

    def test_the_entry_fee(self, sized: Sizing) -> None:
        # 0.0024308 x 88.25 = 0.21451810 rupees per contract
        # 123 x 0.21451810 = 26.38572... rupees = 2638.57 paise -> ceil to 2639
        assert sized.entry_fee_paise == 2_639

    def test_the_exit_fee_is_smaller_because_the_stop_is_lower(self, sized: Sizing) -> None:
        # 0.002406492 x 88.25 = 0.21237292 rupees per contract
        # 123 x 0.21237292 = 26.12187 rupees = 2612.19 paise -> ceil to 2613
        assert sized.exit_fee_paise == 2_613
        assert sized.exit_fee_paise < sized.entry_fee_paise

    def test_both_fees_are_counted(self, sized: Sizing) -> None:
        """The single most expensive thing to get wrong here.

        A stopped-out trade pays a taker fee going in and another coming out.
        Counting one would understate the real loss at the stop by about 5% of
        the figure the trader agreed to — and would do it quietly.
        """
        fees = sized.entry_fee_paise + sized.exit_fee_paise
        # 2639 + 2613 = 5252 paise = Rs 52.52 on a Rs 500 trade.
        assert fees == 5_252
        assert sized.price_loss_paise + fees > sized.loss_at_stop_paise - 100

    def test_no_funding_when_the_rate_is_zero(self, sized: Sizing) -> None:
        assert sized.funding_paise == 0

    def test_the_notional(self, sized: Sizing) -> None:
        # 4120.00 x 0.001 x 123 = 506.76 USD
        assert sized.notional_usd == Decimal("506.76000")

    def test_the_margin_at_five_times(self, sized: Sizing) -> None:
        # 506.76 / 5 = 101.352 USD
        # 101.352 x 88    = 8918.976
        # 101.352 x 0.25  =   25.338
        #                   ---------
        #                   8944.314 rupees = 894 431.4 paise -> ceil 894 432
        assert sized.margin_paise == 894_432
        assert sized.leverage == Decimal(5)

    def test_it_was_not_refused(self, sized: Sizing) -> None:
        assert sized.ok
        assert sized.refusal is None


# ---------------------------------------------------------------------------
# The golden table: all eight beta instruments
# ---------------------------------------------------------------------------
#
# Each row is the same arithmetic as the worked example above, with that
# instrument's contract value, entry and stop (a 1% stop throughout, so the
# rows are comparable). Rs 500 at risk, FX 88.25, taker 5 bps, GST 18%, long, no
# funding.
#
#   symbol, contract_value, entry, stop,
#   expected contracts, loss_at_stop_paise, loss_per_contract_paise
GOLDEN_TABLE = [
    ("XAUTUSD", "0.001", "4120.00", "4078.80", 123, 50_000, 407),
    ("SLVONUSD", "0.1", "52.40", "51.35", 50, 49_100, 981),
    ("OILUSD", "1", "71.80", "70.36", 3, 40_400, 13_449),
    ("QQQBUSD", "0.01", "612.40", "600.15", 43, 49_300, 1_145),
    ("SPYBUSD", "0.01", "694.20", "680.32", 38, 49_300, 1_297),
    ("NVDABUSD", "0.1", "186.50", "182.77", 14, 48_800, 3_484),
    ("TSLABUSD", "0.1", "438.90", "430.12", 6, 49_300, 8_201),
    ("AAPLBUSD", "0.1", "271.30", "265.87", 9, 45_700, 5_072),
]


@pytest.mark.parametrize(
    ("symbol", "contract_value", "entry", "stop", "contracts", "loss_paise", "per_contract"),
    GOLDEN_TABLE,
)
def test_the_golden_table_matches_to_the_paisa(
    symbol: str,
    contract_value: str,
    entry: str,
    stop: str,
    contracts: int,
    loss_paise: int,
    per_contract: int,
) -> None:
    """Spec 01 acceptance test 1, for all eight instruments."""
    sized = size_for_loss(
        spec(symbol, contract_value),
        Side.LONG,
        Decimal(entry),
        Decimal(stop),
        BUDGET_PAISE,
        FX,
    )
    assert sized.contracts == contracts, symbol
    assert sized.loss_at_stop_paise == loss_paise, symbol
    assert sized.loss_per_contract_paise == per_contract, symbol


@pytest.mark.parametrize(
    ("symbol", "contract_value", "entry", "stop", "contracts", "loss_paise", "per_contract"),
    GOLDEN_TABLE,
)
def test_the_loss_never_exceeds_what_he_agreed_to(
    symbol: str,
    contract_value: str,
    entry: str,
    stop: str,
    contracts: int,
    loss_paise: int,
    per_contract: int,
) -> None:
    """The property the whole module exists for, on every instrument.

    Contracts round down, so the computed loss is at or under the budget. The
    headline then rounds up to the whole rupee, which can push it at most 99
    paise above — never further, and never below the real loss.
    """
    sized = size_for_loss(
        spec(symbol, contract_value),
        Side.LONG,
        Decimal(entry),
        Decimal(stop),
        BUDGET_PAISE,
        FX,
    )
    assert sized.loss_at_stop_paise <= BUDGET_PAISE + 99, symbol
    # And it has not under-sized by a whole extra contract's worth.
    assert sized.loss_at_stop_paise + sized.loss_per_contract_paise > BUDGET_PAISE, symbol


@pytest.mark.parametrize(
    ("symbol", "contract_value", "entry", "stop", "contracts", "loss_paise", "per_contract"),
    GOLDEN_TABLE,
)
def test_the_loss_is_within_five_percent_of_an_independent_calculation(
    symbol: str,
    contract_value: str,
    entry: str,
    stop: str,
    contracts: int,
    loss_paise: int,
    per_contract: int,
) -> None:
    """Spec 01 acceptance test 2, fees included.

    The independent calculation is deliberately written a different way round —
    notional first, then one combined fee on the round trip — so that a
    transcription error in ``contracts.py`` does not reproduce itself here.
    """
    sized = size_for_loss(
        spec(symbol, contract_value),
        Side.LONG,
        Decimal(entry),
        Decimal(stop),
        BUDGET_PAISE,
        FX,
    )

    cv, e, s = Decimal(contract_value), Decimal(entry), Decimal(stop)
    count = Decimal(sized.contracts)
    gst = Decimal(1) + Decimal(GST_ON_FEES_BPS_DEFAULT) / Decimal(10_000)

    move_usd = (e - s) * cv * count
    round_trip_notional_usd = (e + s) * cv * count
    fees_usd = round_trip_notional_usd * TAKER * gst
    independent_rupees = (move_usd + fees_usd) * FX

    ours_rupees = paise_to_rupees(sized.loss_at_stop_paise)
    difference = abs(ours_rupees - independent_rupees)
    tolerance = independent_rupees * Decimal("0.05")
    assert difference <= tolerance, f"{symbol}: {ours_rupees} vs {independent_rupees}"


def test_every_beta_instrument_is_in_the_table() -> None:
    """Spec 01 names eight symbols. A table of seven would pass every row."""
    assert len(GOLDEN_TABLE) == 8
    assert {row[0] for row in GOLDEN_TABLE} == {
        "XAUTUSD",
        "SLVONUSD",
        "OILUSD",
        "QQQBUSD",
        "SPYBUSD",
        "NVDABUSD",
        "TSLABUSD",
        "AAPLBUSD",
    }


# ---------------------------------------------------------------------------
# Funding
# ---------------------------------------------------------------------------


class TestFundingIsSizedIn:
    """On anything held beyond a few hours funding is usually bigger than fees.

    Gold again, but with a funding rate of 1 bp per 8-hour interval — three
    intervals a day, so 3 bp of notional a day.

        notional per contract   4120.00 x 0.001          = 4.12 USD
        funding per interval    4.12 x 0.0001            = 0.000412 USD
        intervals per day       24 / 8                   = 3
        funding per day         0.000412 x 3             = 0.001236 USD
        in rupees               0.001236 x 88.25         = 0.109077 rupees

    (0.001236 x 88 = 0.108768, plus 0.001236 x 0.25 = 0.000309.)
    """

    GOLD_FUNDED = spec("XAUTUSD", "0.001", funding_rate="0.0001")
    ENTRY = Decimal("4120.00")
    STOP = Decimal("4078.80")

    def _sized(self, hold_days: str) -> Sizing:
        return size_for_loss(
            self.GOLD_FUNDED,
            Side.LONG,
            self.ENTRY,
            self.STOP,
            BUDGET_PAISE,
            FX,
            Decimal(hold_days),
        )

    def test_one_day_of_funding_costs_a_little(self) -> None:
        sized = self._sized("1")
        # per contract 4.0627905189 + 0.109077 = 4.1718675189 rupees
        # floor(500 / 4.1718675189) = floor(119.8503) = 119
        assert sized.contracts == 119
        # 119 x 0.109077 = 12.980163 rupees = 1298.0163 paise -> ceil 1299
        assert sized.funding_paise == 1_299

    def test_holding_longer_sizes_the_position_smaller(self) -> None:
        """The behaviour that matters: funding is a cost, so it shrinks the size.

        A sizing that ignored funding would hand him 123 contracts for a
        thirty-day hold and a "most you can lose" that is wrong by more than
        the stop distance.
        """
        one_day = self._sized("1")
        thirty_days = self._sized("30")
        assert thirty_days.contracts < one_day.contracts
        assert thirty_days.funding_paise > one_day.funding_paise

    def test_a_long_hold_can_make_funding_the_larger_cost(self) -> None:
        sized = self._sized("30")
        # 30 x 0.1090710 = 3.272130 rupees of funding per contract, against
        # 0.42689102 rupees of fees per contract. Funding is the bigger number.
        assert sized.funding_paise > sized.entry_fee_paise + sized.exit_fee_paise

    def test_a_shorter_funding_interval_costs_more_per_day(self) -> None:
        """24 / interval_hours, so a 1-hour interval is 24 payments a day."""
        hourly = spec("XAUTUSD", "0.001", funding_rate="0.0001", funding_interval_hours=1)
        eight_hourly = self.GOLD_FUNDED
        hourly_sized = size_for_loss(hourly, Side.LONG, self.ENTRY, self.STOP, BUDGET_PAISE, FX)
        eight_sized = size_for_loss(
            eight_hourly, Side.LONG, self.ENTRY, self.STOP, BUDGET_PAISE, FX
        )
        assert hourly_sized.funding_paise > eight_sized.funding_paise
        assert hourly_sized.contracts < eight_sized.contracts

    def test_a_negative_funding_rate_pays_him_and_sizes_bigger(self) -> None:
        """Shorts pay longs when the rate is negative. It is a real cost either
        way round, and the sign has to carry through rather than be abs()'d."""
        paid = spec("XAUTUSD", "0.001", funding_rate="-0.0001")
        sized = size_for_loss(paid, Side.LONG, self.ENTRY, self.STOP, BUDGET_PAISE, FX)
        assert sized.contracts > 123
        assert sized.funding_paise < 0


# ---------------------------------------------------------------------------
# Rounding directions
# ---------------------------------------------------------------------------


class TestTheTwoRoundingsPointOppositeWays:
    def test_contracts_round_down_even_at_point_nine_nine(self) -> None:
        """A size that rounded up would risk more than the rupees he named."""
        # Loss per contract is engineered so the budget buys 1.99 contracts:
        # entry 100, stop 90, cv 1, no fee, FX 1 -> 10 rupees per contract.
        # Rs 19.90 = 1990 paise. floor(19.90 / 10) = 1.
        free = spec("TEST", "1", taker=Decimal(0))
        sized = size_for_loss(free, Side.LONG, Decimal(100), Decimal(90), 1_990, Decimal(1))
        assert sized.contracts == 1

    def test_the_headline_loss_rounds_up_to_the_whole_rupee(self) -> None:
        # 1 contract x 10 rupees exactly = Rs 10, already whole.
        free = spec("TEST", "1", taker=Decimal(0))
        exact = size_for_loss(free, Side.LONG, Decimal(100), Decimal(90), 1_000, Decimal(1))
        assert exact.loss_at_stop_paise == 1_000

        # Now a stop distance of 9.5 -> 9.50 rupees per contract.
        # Rs 10 budget buys floor(10 / 9.5) = 1 contract, loss 9.50 -> ceil Rs 10.
        part = size_for_loss(free, Side.LONG, Decimal(100), Decimal("90.5"), 1_000, Decimal(1))
        assert part.contracts == 1
        assert part.loss_at_stop_paise == 1_000  # not 950

    def test_the_breakdown_rounds_to_the_paise_not_the_rupee(self) -> None:
        """Otherwise a 41-paise fee shows as Rs 1 and the parts stop summing.

        ``money.cost_paise_round_up`` exists for exactly this: the headline is
        the one figure that rounds to the whole rupee.
        """
        sized = size_for_loss(
            spec("XAUTUSD", "0.001"),
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
        )
        # 2639 and 2613 paise: not multiples of 100, so not rupee-rounded.
        assert sized.entry_fee_paise % 100 != 0
        assert sized.exit_fee_paise % 100 != 0

    def test_the_parts_sum_to_the_whole_within_the_rounding(self) -> None:
        """Each part rounds up independently, so they can exceed the exact
        total by a paise each. That direction is deliberate — a cost shown
        smaller than it is, is the error that costs him money — and it is
        asserted rather than left as a surprise."""
        sized = size_for_loss(
            spec("XAUTUSD", "0.001"),
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
        )
        parts = (
            sized.price_loss_paise
            + sized.entry_fee_paise
            + sized.exit_fee_paise
            + sized.funding_paise
        )
        # Exact total is 499.72323 rupees = 49 972.32 paise. Three parts, each
        # rounded up by under a paise, so the sum is within 3 paise of it.
        assert abs(parts - 49_972) <= 3
        # And the headline, rounded up to the rupee, is at or above the parts.
        assert sized.loss_at_stop_paise >= parts

    def test_margin_rounds_up_too(self) -> None:
        """Understating what a position ties up is how D2's "20% spare" check
        passes an order it should have blocked."""
        sized = size_for_loss(
            spec("XAUTUSD", "0.001"),
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
        )
        # 506.76 / 5 x 88.25 = 8944.314 rupees -> 894 431.4 paise -> 894 432
        assert sized.margin_paise == 894_432


class TestGstAppliesToTheFeeNotTheNotional:
    def test_gst_increases_the_fee_by_eighteen_percent(self) -> None:
        """Worth a test of its own because the plausible mistake — multiplying
        the notional by 1.18 — is off by a factor of about two thousand, while
        omitting GST entirely is off by 18% of the fees and looks fine."""
        no_gst = size_for_loss(
            spec("XAUTUSD", "0.001"),
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
            gst_bps=0,
        )
        with_gst = size_for_loss(
            spec("XAUTUSD", "0.001"),
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
            gst_bps=1_800,
        )
        # Compared per contract, because a cheaper trade fits more contracts in
        # the same Rs 500: without GST the budget buys 125, not 123. Comparing
        # the totals would be comparing two different positions.
        bare_per_contract = Decimal(no_gst.entry_fee_paise) / no_gst.contracts
        with_per_contract = Decimal(with_gst.entry_fee_paise) / with_gst.contracts

        # 18.184 x 1.18 = 21.457, against 21.455 — the difference is the paise
        # rounding on two different contract counts.
        assert with_per_contract == pytest.approx(
            bare_per_contract * Decimal("1.18"), abs=Decimal("0.01")
        )
        assert no_gst.contracts > with_gst.contracts

    def test_the_default_is_eighteen_percent(self) -> None:
        assert GST_ON_FEES_BPS_DEFAULT == 1_800


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


class TestRefusals:
    GOLD = spec("XAUTUSD", "0.001")
    ENTRY = Decimal("4120.00")
    STOP = Decimal("4078.80")

    def test_too_little_money_is_below_min_size(self) -> None:
        """Spec 01's edge state: "Too small; raise the amount".

        Oil at a contract value of 1 costs Rs 134.49 a contract to risk, so
        Rs 100 buys none.
        """
        oil = spec("OILUSD", "1")
        sized = size_for_loss(oil, Side.LONG, Decimal("71.80"), Decimal("70.36"), 10_000, FX)
        assert sized.refusal is SizingRefusal.BELOW_MIN_SIZE
        assert sized.contracts == 0

    def test_a_venue_minimum_above_the_computed_size_also_refuses(self) -> None:
        """Not just "fewer than one" — fewer than the venue will accept."""
        chunky = spec("XAUTUSD", "0.001", min_size=500)
        sized = size_for_loss(chunky, Side.LONG, self.ENTRY, self.STOP, BUDGET_PAISE, FX)
        # 123 contracts is plenty, but the venue wants 500 at a time.
        assert sized.refusal is SizingRefusal.BELOW_MIN_SIZE

    def test_a_longs_stop_above_its_entry_is_refused(self) -> None:
        """Not a smaller loss — a certain one, and a per-contract loss with the
        wrong sign, which would size the position enormous."""
        sized = size_for_loss(
            self.GOLD, Side.LONG, self.ENTRY, self.ENTRY + Decimal(10), BUDGET_PAISE, FX
        )
        assert sized.refusal is SizingRefusal.STOP_ON_THE_WRONG_SIDE

    def test_a_shorts_stop_below_its_entry_is_refused(self) -> None:
        sized = size_for_loss(
            self.GOLD, Side.SHORT, self.ENTRY, self.ENTRY - Decimal(10), BUDGET_PAISE, FX
        )
        assert sized.refusal is SizingRefusal.STOP_ON_THE_WRONG_SIDE

    def test_a_stop_equal_to_the_entry_is_refused(self) -> None:
        """Zero stop distance. The division would be by the fees alone, so the
        size would be enormous and "most you can lose" meaningless."""
        sized = size_for_loss(self.GOLD, Side.LONG, self.ENTRY, self.ENTRY, BUDGET_PAISE, FX)
        assert sized.refusal is SizingRefusal.STOP_EQUALS_ENTRY

    def test_leverage_above_the_ceiling_is_refused(self) -> None:
        """Rule 2. Refused here as well as in the risk engine, because the card
        is built before the risk engine ever sees it."""
        sized = size_for_loss(
            self.GOLD,
            Side.LONG,
            self.ENTRY,
            self.STOP,
            BUDGET_PAISE,
            FX,
            leverage=Decimal(6),
        )
        assert sized.refusal is SizingRefusal.ABOVE_LEVERAGE_CEILING

    def test_exactly_five_times_is_allowed(self) -> None:
        sized = size_for_loss(
            self.GOLD,
            Side.LONG,
            self.ENTRY,
            self.STOP,
            BUDGET_PAISE,
            FX,
            leverage=Decimal(5),
        )
        assert sized.ok

    def test_zero_or_negative_leverage_is_refused(self) -> None:
        for bad in (Decimal(0), Decimal(-2)):
            sized = size_for_loss(
                self.GOLD, Side.LONG, self.ENTRY, self.STOP, BUDGET_PAISE, FX, leverage=bad
            )
            assert sized.refusal is SizingRefusal.ABOVE_LEVERAGE_CEILING

    def test_a_refusal_carries_no_half_computed_position(self) -> None:
        """Returning partial numbers beside a refusal is how a caller ends up
        rendering a size it was told not to use."""
        sized = size_for_loss(self.GOLD, Side.LONG, self.ENTRY, self.ENTRY, BUDGET_PAISE, FX)
        assert not sized.ok
        assert sized.contracts == 0
        assert sized.loss_at_stop_paise == 0
        assert sized.notional_usd == Decimal(0)
        assert sized.margin_paise == 0


class TestShortsAndLowerLeverage:
    GOLD = spec("XAUTUSD", "0.001")

    def test_a_short_sizes_the_same_as_a_long_on_a_mirrored_stop(self) -> None:
        """The loss at the stop is |E - S| either way: the arithmetic is
        symmetric, and only the direction of the refusal check is not."""
        long_side = size_for_loss(
            self.GOLD,
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
        )
        short_side = size_for_loss(
            self.GOLD,
            Side.SHORT,
            Decimal("4078.80"),
            Decimal("4120.00"),
            BUDGET_PAISE,
            FX,
        )
        assert long_side.contracts == short_side.contracts
        assert long_side.loss_at_stop_paise == short_side.loss_at_stop_paise

    def test_lower_leverage_ties_up_more_margin_and_changes_nothing_else(self) -> None:
        """Leverage decides the margin, not the risk. The size comes from the
        rupee loss at the stop, which is why rule 1 puts leverage one tap
        behind."""
        at_five = size_for_loss(
            self.GOLD,
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
            leverage=Decimal(5),
        )
        at_two = size_for_loss(
            self.GOLD,
            Side.LONG,
            Decimal("4120.00"),
            Decimal("4078.80"),
            BUDGET_PAISE,
            FX,
            leverage=Decimal(2),
        )
        assert at_two.contracts == at_five.contracts
        assert at_two.loss_at_stop_paise == at_five.loss_at_stop_paise
        # 506.76 / 2 vs / 5: two and a half times the margin.
        assert at_two.margin_paise > at_five.margin_paise

    def test_the_side_accepts_the_database_string(self) -> None:
        """`orders.side` is text. A caller reading a row should not have to
        convert it by hand."""
        sized = size_for_loss(
            self.GOLD, "long", Decimal("4120.00"), Decimal("4078.80"), BUDGET_PAISE, FX
        )
        assert sized.contracts == 123

    def test_an_unknown_side_raises(self) -> None:
        with pytest.raises(ValueError, match="sideways"):
            size_for_loss(
                self.GOLD,
                "sideways",
                Decimal("4120.00"),
                Decimal("4078.80"),
                BUDGET_PAISE,
                FX,
            )


def test_a_bigger_budget_buys_proportionally_more() -> None:
    """A sanity check on linearity: doubling the rupees roughly doubles the size.

    Not exact, because contracts round down — which is the point: the error is
    always downwards.
    """
    gold = spec("XAUTUSD", "0.001")
    small = size_for_loss(gold, Side.LONG, Decimal("4120.00"), Decimal("4078.80"), 50_000, FX)
    large = size_for_loss(gold, Side.LONG, Decimal("4120.00"), Decimal("4078.80"), 100_000, FX)
    assert large.contracts in (small.contracts * 2, small.contracts * 2 + 1)


def test_a_weaker_rupee_buys_fewer_contracts() -> None:
    """Every cost in the formula is in dollars until the FX multiplication, so a
    higher rupees-per-dollar rate means each contract risks more rupees."""
    gold = spec("XAUTUSD", "0.001")
    at_88 = size_for_loss(
        gold, Side.LONG, Decimal("4120.00"), Decimal("4078.80"), BUDGET_PAISE, Decimal("88.25")
    )
    at_95 = size_for_loss(
        gold, Side.LONG, Decimal("4120.00"), Decimal("4078.80"), BUDGET_PAISE, Decimal("95.00")
    )
    assert at_95.contracts < at_88.contracts


def test_no_float_reaches_the_result() -> None:
    """R10 as a runtime check, beside the static one in
    ``scripts/check_no_float_money.py``."""
    sized = size_for_loss(
        spec("XAUTUSD", "0.001"),
        Side.LONG,
        Decimal("4120.00"),
        Decimal("4078.80"),
        BUDGET_PAISE,
        FX,
    )
    assert isinstance(sized.notional_usd, Decimal)
    assert isinstance(sized.leverage, Decimal)
    for paise in (
        sized.loss_at_stop_paise,
        sized.loss_per_contract_paise,
        sized.entry_fee_paise,
        sized.exit_fee_paise,
        sized.funding_paise,
        sized.price_loss_paise,
        sized.margin_paise,
    ):
        assert isinstance(paise, int)
        assert not isinstance(paise, bool)
