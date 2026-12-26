"""Money.

The engine owns the ledger, so these guard the representation everything else
is built on.
"""

from __future__ import annotations

import pytest

from fortitude_engine.money import (
    Currency,
    basis_points,
    format_money,
    format_rate,
    money,
    percent,
    quantize,
    quantize_to_step,
    round_to_tick,
)


class TestExactness:
    def test_decimal_addition_is_exact(self) -> None:
        """The float version of this is 0.30000000000000004."""
        assert money("0.1") + money("0.2") == money("0.3")

    def test_a_float_is_refused_outright(self) -> None:
        """Decimal(0.1) captures the float's error and carries it forever."""
        with pytest.raises(TypeError, match="float"):
            money(0.1)  # type: ignore[arg-type]

    def test_nonsense_is_rejected_with_a_clear_message(self) -> None:
        with pytest.raises(ValueError, match="valid decimal"):
            money("not-a-number")

    def test_it_holds_a_notional_that_would_overflow_a_scaled_integer(self) -> None:
        """Eight decimals on a large position passes 2^53 and a 64-bit int."""
        huge = money("98765432.12345678")
        assert huge * money("1000") == money("98765432123.45678")


class TestQuantize:
    def test_rounds_to_the_currency_precision(self) -> None:
        assert quantize(money("1.123456789"), Currency.USDT) == money("1.12345679")
        assert quantize(money("1.005"), Currency.INR) == money("1.01")

    def test_rounds_a_quantity_down_to_a_valid_step(self) -> None:
        """Down, not nearest: rounding up asks for more than the margin covers."""
        assert quantize_to_step(money("1.2349"), money("0.001")) == money("1.234")
        assert quantize_to_step(money("1.2"), money("0.5")) == money("1.0")

    def test_rounds_a_price_to_the_nearest_tick(self) -> None:
        assert round_to_tick(money("100.26"), money("0.5")) == money("100.5")
        assert round_to_tick(money("100.24"), money("0.5")) == money("100.0")

    def test_rejects_a_non_positive_step_or_tick(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            quantize_to_step(money("1"), money("0"))
        with pytest.raises(ValueError, match="positive"):
            round_to_tick(money("1"), money("0"))


class TestRates:
    def test_basis_points(self) -> None:
        # 5 bps of 10,000 = 5
        assert basis_points(money("10000"), 5) == money("5")

    def test_percent(self) -> None:
        assert percent(money("100"), 18) == money("18")

    def test_a_negative_rate_gives_a_negative_amount(self) -> None:
        """A maker rebate is a negative fee."""
        assert basis_points(money("10000"), -1) == money("-1")


class TestFormatting:
    def test_crypto_keeps_its_ticker(self) -> None:
        assert format_money(money("1234.5"), Currency.USDT) == "1,234.50 USDT"

    def test_rupees_group_the_indian_way(self) -> None:
        assert format_money(money("123456.78"), Currency.INR) == "₹1,23,456.78"

    def test_large_rupee_amounts_keep_pair_grouping(self) -> None:
        assert format_money(money("12345678"), Currency.INR) == "₹1,23,45,678.00"

    def test_bitcoin_shows_all_eight_places(self) -> None:
        assert format_money(money("0.12345678"), Currency.BTC) == "0.12345678 BTC"

    def test_negatives_carry_the_sign(self) -> None:
        assert format_money(money("-1234.5"), Currency.USDT) == "-1,234.50 USDT"

    def test_a_funding_rate_needs_four_decimals(self) -> None:
        """At two it would read as +0.00%, which is the wrong impression."""
        assert format_rate(money("0.0001")) == "+0.0100%"
        assert format_rate(money("-0.000075")) == "-0.0075%"
