"""R10: exact money.

Rupees are an integer number of paise. USD prices, contract values, fees and
rates are exact decimals. Never float. These tests pin the two rounding
directions, because getting either backwards costs a trader money:

- **sizes round down**, so a position is never larger than the rupees he said
  he was willing to lose;
- **losses round up**, so "most you can lose" is never shown lower than it is.

The guard in ``scripts/check_no_float_money.py`` makes sure no float appears in
``money.py`` at all. These tests are about the behaviour on top of that.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import pytest

from fortitude_core.money import (
    MONEY_CONTEXT,
    Paise,
    add,
    bps_of,
    cost_paise_round_up,
    decimal_str,
    format_paise,
    loss_paise_round_up,
    paise_to_rupees,
    parse_decimal,
    rupees_to_paise,
    size_round_down,
)


class TestPaiseAndRupees:
    def test_a_whole_rupee_is_a_hundred_paise(self) -> None:
        assert rupees_to_paise(Decimal("1")) == 1_00

    def test_exact_paise_survive_the_round_trip(self) -> None:
        assert paise_to_rupees(Paise(123_456_78)) == Decimal("123456.78")

    def test_sub_paise_rupees_are_refused_rather_than_rounded(self) -> None:
        """0.001 rupees is not a representable amount. Inventing one is worse."""
        with pytest.raises(ValueError, match="whole paise"):
            rupees_to_paise(Decimal("1.001"))

    def test_a_float_is_refused_outright(self) -> None:
        with pytest.raises(TypeError, match="Decimal"):
            rupees_to_paise(1.5)  # type: ignore[arg-type]

    def test_paise_are_integers_not_decimals(self) -> None:
        value = rupees_to_paise(Decimal("10.50"))
        assert isinstance(value, int)
        assert not isinstance(value, Decimal)
        assert value == 1_050


class TestSizesRoundDown:
    """A size that rounds up risks more than he agreed to."""

    def test_it_truncates_rather_than_rounding(self) -> None:
        assert size_round_down(Decimal("30.99")) == 30

    def test_it_truncates_at_a_half_too(self) -> None:
        assert size_round_down(Decimal("30.5")) == 30

    def test_an_exact_integer_is_unchanged(self) -> None:
        assert size_round_down(Decimal("30")) == 30

    def test_it_rounds_towards_zero_on_the_negative_side(self) -> None:
        # A short position's size is carried as a positive number with a side,
        # but if a signed value ever reaches here it must not grow either.
        assert size_round_down(Decimal("-30.99")) == -30

    def test_below_one_contract_is_zero_not_one(self) -> None:
        """The risk engine turns this into BELOW_MIN_SIZE rather than a trade."""
        assert size_round_down(Decimal("0.99")) == 0


class TestLossesRoundUp:
    """ "Most you can lose" must never read lower than the truth."""

    def test_a_fraction_of_a_rupee_rounds_up_to_the_rupee(self) -> None:
        assert loss_paise_round_up(Decimal("1234.01")) == Paise(123_500)

    def test_a_whole_rupee_is_unchanged(self) -> None:
        assert loss_paise_round_up(Decimal("1234")) == Paise(123_400)

    def test_a_single_paise_rounds_up_to_a_rupee(self) -> None:
        assert loss_paise_round_up(Decimal("0.01")) == Paise(100)

    def test_the_magnitude_grows_on_the_negative_side_too(self) -> None:
        """A loss is a loss whichever sign it is carried with."""
        assert loss_paise_round_up(Decimal("-1234.01")) == Paise(-123_500)

    def test_zero_stays_zero(self) -> None:
        assert loss_paise_round_up(Decimal("0")) == Paise(0)


class TestTheDecimalContext:
    def test_it_carries_enough_digits_for_a_contract_notional(self) -> None:
        # NUMERIC(38,18) in Postgres; the Python context has to match or the
        # two disagree on a value the database accepted.
        assert MONEY_CONTEXT.prec == 38

    def test_a_long_division_keeps_its_precision(self) -> None:
        result = MONEY_CONTEXT.divide(Decimal(1), Decimal(3))
        assert len(result.as_tuple().digits) == 38

    def test_parse_decimal_takes_the_strings_json_carries(self) -> None:
        assert parse_decimal("2650.50") == Decimal("2650.50")
        assert parse_decimal("-0.000000000000000001") == Decimal("-1E-18")

    def test_parse_decimal_refuses_a_float(self) -> None:
        with pytest.raises(TypeError, match="Decimal"):
            parse_decimal(2650.5)  # type: ignore[arg-type]

    def test_parse_decimal_refuses_nonsense_rather_than_returning_nan(self) -> None:
        for bad in ("nan", "NaN", "inf", "-Infinity", "", "two thousand"):
            with pytest.raises((ValueError, InvalidOperation)):
                parse_decimal(bad)

    def test_decimal_str_round_trips_through_json(self) -> None:
        assert decimal_str(Decimal("2650.50")) == "2650.50"
        # No exponent form: the wire format is what the JSON Schema's
        # decimal_str pattern accepts, which is plain digits and a dot.
        assert decimal_str(Decimal("1E-18")) == "0.000000000000000001"
        assert decimal_str(Decimal("1E+5")) == "100000"


class TestArithmeticStaysExact:
    def test_adding_paise_is_integer_addition(self) -> None:
        assert add(Paise(1), Paise(2)) == Paise(3)

    def test_bps_of_a_rupee_amount_rounds_down(self) -> None:
        # 2% of Rs 10,000 is Rs 200 exactly.
        assert bps_of(Paise(10_000_00), 200) == Paise(200_00)

    def test_bps_rounds_down_so_a_limit_is_never_widened(self) -> None:
        """A per-trade cap that rounded up would allow more risk than signed."""
        # 2% of 1 paise is 0.0002 paise.
        assert bps_of(Paise(1), 200) == Paise(0)

    def test_bps_of_a_negative_amount_rounds_towards_zero(self) -> None:
        assert bps_of(Paise(-10_000_00), 200) == Paise(-200_00)


class TestFormatting:
    """Python formats rupees for push, email and WhatsApp. The web has its own."""

    def test_it_groups_in_lakhs_and_crores(self) -> None:
        assert format_paise(Paise(123_456_78)) == "₹1,23,456.78"

    def test_a_crore(self) -> None:
        assert format_paise(Paise(10_000_000_00)) == "₹1,00,00,000.00"

    def test_small_amounts_need_no_grouping(self) -> None:
        assert format_paise(Paise(100)) == "₹1.00"
        assert format_paise(Paise(99)) == "₹0.99"
        assert format_paise(Paise(0)) == "₹0.00"

    def test_thousands_take_one_separator(self) -> None:
        assert format_paise(Paise(1_000_00)) == "₹1,000.00"

    def test_ten_thousands_group_indian_style(self) -> None:
        # 10,000 in Indian grouping, not 10,000 US-style by accident.
        assert format_paise(Paise(10_000_00)) == "₹10,000.00"
        assert format_paise(Paise(100_000_00)) == "₹1,00,000.00"

    def test_the_minus_sign_sits_outside_the_symbol(self) -> None:
        assert format_paise(Paise(-123_456_78)) == "-₹1,23,456.78"

    def test_whole_rupees_on_request(self) -> None:
        assert format_paise(Paise(123_456_78), whole=True) == "₹1,23,457"

    def test_it_stays_exact_past_what_a_float_could_hold(self) -> None:
        # 2**53 paise and beyond. Python ints do not care, which is the point.
        assert format_paise(Paise(9_007_199_254_740_993)) == "₹9,00,71,99,25,47,409.93"


class TestCostRoundsUpToThePaise:
    """The third rounding direction, and why it is not the second.

    ``loss_paise_round_up`` rounds to the whole *rupee*, which is right for the
    one headline figure the trader agrees to and wrong for the breakdown beside
    it: a 41-paise fee shown as Rs 1, four times over, is a card whose parts
    visibly disagree with its total. So the headline rounds to the rupee, every
    component rounds to the paise, and both round **against the trade**.
    """

    def test_a_fraction_of_a_paise_rounds_up(self) -> None:
        # 2638.57 paise is not a whole paise; the trade pays the next one.
        assert cost_paise_round_up(Decimal("26.3857")) == Paise(2_639)

    def test_a_whole_paise_is_left_alone(self) -> None:
        assert cost_paise_round_up(Decimal("26.39")) == Paise(2_639)

    def test_it_does_not_round_to_the_rupee(self) -> None:
        """The difference from loss_paise_round_up, stated directly."""
        assert cost_paise_round_up(Decimal("26.3857")) == Paise(2_639)
        assert loss_paise_round_up(Decimal("26.3857")) == Paise(2_700)

    def test_a_tiny_cost_still_costs_a_paise(self) -> None:
        """Never zero. A cost rounded to nothing is a cost that stops being
        counted, and funding on a short hold is exactly that size."""
        assert cost_paise_round_up(Decimal("0.0001")) == Paise(1)

    def test_zero_is_zero(self) -> None:
        assert cost_paise_round_up(Decimal(0)) == Paise(0)

    def test_the_magnitude_grows_on_both_sides_of_zero(self) -> None:
        """A negative cost is money coming back — funding paid to a long. Its
        magnitude rounds up too, so the figure stays conservative whichever way
        it points."""
        assert cost_paise_round_up(Decimal("-26.3857")) == Paise(-2_639)

    def test_a_float_is_refused_at_the_boundary(self) -> None:
        with pytest.raises(TypeError, match="Decimal"):
            cost_paise_round_up(26.3857)  # type: ignore[arg-type]

    def test_it_stays_exact_at_eighteen_decimal_places(self) -> None:
        """NUMERIC(38,18) is the column, so this is the finest input possible."""
        assert cost_paise_round_up(Decimal("1.000000000000000001")) == Paise(101)
