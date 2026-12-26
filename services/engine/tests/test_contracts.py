"""Contract maths, written before the maths (CLAUDE.md: test first on the money path).

Every figure here is hand-computed in the test, so the implementation has
something to be wrong against.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_core.money import Paise
from fortitude_engine.contracts import (
    GST_ON_FEES_BPS,
    backing_ratio,
    cross_backing_paise,
    fee_usd,
    funding_per_day_usd,
    gst_usd,
    initial_margin_usd,
    liquidation_price,
    loss_per_contract_usd,
    notional_usd,
    round_to_tick,
    size_from_risk,
    usd_to_paise,
)
from fortitude_engine.testing import spec_for

D = Decimal


def test_notional_is_price_times_contract_value_times_contracts() -> None:
    assert notional_usd(price=D("3000"), contract_value=D("0.001"), contracts=10) == D("30")


def test_notional_refuses_a_float() -> None:
    with pytest.raises(TypeError):
        notional_usd(price=3000.0, contract_value=D("0.001"), contracts=10)  # type: ignore[arg-type]


def test_initial_margin_is_notional_over_leverage() -> None:
    assert initial_margin_usd(notional=D("1000"), leverage=D(5)) == D("200")


def test_initial_margin_refuses_zero_leverage() -> None:
    with pytest.raises(ValueError, match="leverage"):
        initial_margin_usd(notional=D("1000"), leverage=D(0))


def test_fee_and_gst() -> None:
    # 0.05% taker on $1,000 notional is 50 cents; GST is 18% of that.
    fee = fee_usd(notional=D("1000"), rate=D("0.0005"))
    assert fee == D("0.5")
    assert gst_usd(fee) == D("0.09")
    assert GST_ON_FEES_BPS == 1800


def test_gst_is_never_charged_on_a_maker_rebate() -> None:
    assert gst_usd(D("-0.5")) == D(0)


def test_usd_to_paise_rounds_half_up() -> None:
    # $1.005 at 84 rupees is 84.42 rupees = 8442 paise exactly.
    assert usd_to_paise(D("1.005"), fx_rate=D("84")) == Paise(8442)
    # Half a paise rounds away from zero.
    assert usd_to_paise(D("0.1"), fx_rate=D("0.05")) == Paise(1)


def test_liquidation_price_long_and_short() -> None:
    # Long at 100, 5x, 0.5% maintenance: 100 * (1 - 0.2 + 0.005) = 80.5
    assert liquidation_price(
        entry=D(100), leverage=D(5), maintenance_margin_fraction=D("0.005"), side="long"
    ) == D("80.5")
    # Short at 100, 5x: 100 * (1 + 0.2 - 0.005) = 119.5
    assert liquidation_price(
        entry=D(100), leverage=D(5), maintenance_margin_fraction=D("0.005"), side="short"
    ) == D("119.5")


def test_liquidation_price_moves_away_as_leverage_falls() -> None:
    far = liquidation_price(
        entry=D(100), leverage=D(2), maintenance_margin_fraction=D("0.005"), side="long"
    )
    near = liquidation_price(
        entry=D(100), leverage=D(5), maintenance_margin_fraction=D("0.005"), side="long"
    )
    assert far < near


def test_round_to_tick_towards_the_book() -> None:
    # A buy's limit rounds down so it never pays more than asked.
    assert round_to_tick(D("100.37"), tick=D("0.05"), side="long") == D("100.35")
    # A sell's limit rounds up so it never sells cheaper than asked.
    assert round_to_tick(D("100.37"), tick=D("0.05"), side="short") == D("100.40")


def test_round_to_tick_refuses_a_zero_tick() -> None:
    with pytest.raises(ValueError, match="tick"):
        round_to_tick(D("100"), tick=D(0), side="long")


def test_funding_per_day_scales_by_the_interval() -> None:
    # 0.01% every 8 hours is three settlements a day on $10,000.
    assert funding_per_day_usd(notional=D("10000"), rate=D("0.0001"), interval_hours=8) == D("3")
    assert funding_per_day_usd(notional=D("10000"), rate=D("0.0001"), interval_hours=4) == D("6")


def test_loss_per_contract_includes_fees_gst_and_funding() -> None:
    spec = spec_for("GOLD", contract_value=D("0.01"), taker_fee_rate=D("0.0005"))
    # One contract: entry 2000, stop 1900 -> 100 * 0.01 = $1 of price loss.
    # Entry notional 2000*0.01 = $20, exit notional 1900*0.01 = $19.
    # Fees 0.05% of each: 0.01 + 0.0095 = 0.0195; GST 18% = 0.00351.
    # Funding: one day at 0.01% per 8h on $20 = 0.006.
    loss = loss_per_contract_usd(
        entry=D("2000"),
        stop=D("1900"),
        spec=spec,
        hold_days=D(1),
        funding_rate=D("0.0001"),
    )
    # 1 + 0.0195 + 0.00351 + 0.006
    assert loss == D("1.02901")


def test_loss_per_contract_is_symmetric_for_a_short() -> None:
    spec = spec_for("GOLD", contract_value=D("0.01"), taker_fee_rate=D("0.0005"))
    long_loss = loss_per_contract_usd(
        entry=D("2000"), stop=D("1900"), spec=spec, hold_days=D(0), funding_rate=D(0)
    )
    short_loss = loss_per_contract_usd(
        entry=D("1900"), stop=D("2000"), spec=spec, hold_days=D(0), funding_rate=D(0)
    )
    assert long_loss == short_loss


def test_loss_per_contract_refuses_a_stop_on_the_entry() -> None:
    spec = spec_for("GOLD")
    with pytest.raises(ValueError, match="stop"):
        loss_per_contract_usd(
            entry=D("2000"), stop=D("2000"), spec=spec, hold_days=D(0), funding_rate=D(0)
        )


def test_size_from_risk_rounds_down() -> None:
    # Rs 500 of risk, Rs 64 per contract: 7.8 contracts -> 7.
    assert size_from_risk(Paise(50_000), loss_per_contract_paise=Paise(6_400)) == 7


def test_size_from_risk_is_zero_below_one_contract() -> None:
    assert size_from_risk(Paise(100), loss_per_contract_paise=Paise(6_400)) == 0


def test_size_from_risk_refuses_a_zero_loss_per_contract() -> None:
    with pytest.raises(ValueError, match="loss per contract"):
        size_from_risk(Paise(50_000), loss_per_contract_paise=Paise(0))


# ---------------------------------------------------------------------------
# margin mode: one formula, parameterised on what backs the position
# ---------------------------------------------------------------------------


def _liquidation_price_before_margin_modes(
    *, entry: Decimal, leverage: Decimal, maintenance_margin_fraction: Decimal, side: str
) -> Decimal:
    """The function exactly as it stood before margin modes, frozen verbatim.

    It lives in the test so the pin below compares against the real old
    arithmetic and not against the new code agreeing with itself.
    """
    from fortitude_core.money import MONEY_CONTEXT

    reciprocal = MONEY_CONTEXT.divide(Decimal(1), leverage)
    if side == "long":
        factor = Decimal(1) - reciprocal + maintenance_margin_fraction
    else:
        factor = Decimal(1) + reciprocal - maintenance_margin_fraction
    return MONEY_CONTEXT.multiply(entry, factor)


@pytest.mark.parametrize("side", ["long", "short"])
@pytest.mark.parametrize("leverage", [D(1), D(2), D(3), D(4), D(5), D("2.5")])
@pytest.mark.parametrize("mmr", [D("0.005"), D("0.01"), D("0.0125"), D("0.025")])
@pytest.mark.parametrize("entry", [D("100"), D("3012.35"), D("0.0007"), D("62145.5")])
def test_isolated_liquidation_is_numerically_identical_to_before_margin_modes(
    side: str, leverage: Decimal, mmr: Decimal, entry: Decimal
) -> None:
    """This change must not move a single existing number (all 38 digits)."""
    old = _liquidation_price_before_margin_modes(
        entry=entry, leverage=leverage, maintenance_margin_fraction=mmr, side=side
    )
    new = liquidation_price(
        entry=entry,
        leverage=leverage,
        maintenance_margin_fraction=mmr,
        side=side,  # type: ignore[arg-type]
    )
    assert new == old
    assert str(new) == str(old)  # same digits, same exponent, not merely equal in value


@pytest.mark.parametrize("side", ["long", "short"])
@pytest.mark.parametrize("leverage", [D(1), D(2), D(3), D(5)])
def test_isolated_is_the_cross_formula_with_the_positions_own_margin_as_backing(
    side: str, leverage: Decimal
) -> None:
    """Substituting backing = notional / leverage gives today's result."""
    notional = D("1000")
    own_margin = initial_margin_usd(notional=notional, leverage=leverage)
    via_backing = liquidation_price(
        entry=D("100"),
        leverage=leverage,
        maintenance_margin_fraction=D("0.005"),
        side=side,  # type: ignore[arg-type]
        backing_to_notional=backing_ratio(backing_usd=own_margin, notional=notional),
    )
    isolated = liquidation_price(
        entry=D("100"),
        leverage=leverage,
        maintenance_margin_fraction=D("0.005"),
        side=side,  # type: ignore[arg-type]
    )
    assert via_backing == isolated


def test_cross_liquidation_is_further_away_when_the_account_backs_more_than_the_margin() -> None:
    # Notional 1000, own margin 200 (5x). The account has 600 free to back it.
    ratio = backing_ratio(backing_usd=D("600"), notional=D("1000"))
    assert ratio == D("0.6")
    # Long at 100: 100 * (1 - 0.6 + 0.005) = 40.5. Isolated would be 80.5.
    assert liquidation_price(
        entry=D(100),
        leverage=D(5),
        maintenance_margin_fraction=D("0.005"),
        side="long",
        backing_to_notional=ratio,
    ) == D("40.5")
    # Short at 100: 100 * (1 + 0.6 - 0.005) = 159.5. Isolated would be 119.5.
    assert liquidation_price(
        entry=D(100),
        leverage=D(5),
        maintenance_margin_fraction=D("0.005"),
        side="short",
        backing_to_notional=ratio,
    ) == D("159.5")


def test_a_long_backed_by_more_than_its_whole_value_cannot_be_liquidated_below_zero() -> None:
    assert (
        liquidation_price(
            entry=D(100),
            leverage=D(5),
            maintenance_margin_fraction=D("0.005"),
            side="long",
            backing_to_notional=D(2),
        )
        == 0
    )


def test_backing_must_be_positive_and_decimal() -> None:
    kwargs = {
        "entry": D(100),
        "leverage": D(5),
        "maintenance_margin_fraction": D("0.005"),
        "side": "long",
    }
    with pytest.raises(ValueError, match="backing_to_notional"):
        liquidation_price(**kwargs, backing_to_notional=D(0))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        liquidation_price(**kwargs, backing_to_notional=0.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="notional"):
        backing_ratio(backing_usd=D(1), notional=D(0))


def test_cross_backing_is_free_balance_less_the_reserve_and_never_below_own_margin() -> None:
    # Equity Rs 25,000 (2,500,000 paise); nothing else locked; own margin Rs 1,000.
    assert cross_backing_paise(
        equity_paise=Paise(2_500_000),
        other_margin_paise=Paise(0),
        own_margin_paise=Paise(100_000),
    ) == Paise(2_000_000)  # 25,000 - 20% reserve of 5,000
    # Other positions hold Rs 8,000: 25,000 - 8,000 - 5,000 = 12,000.
    assert cross_backing_paise(
        equity_paise=Paise(2_500_000),
        other_margin_paise=Paise(800_000),
        own_margin_paise=Paise(100_000),
    ) == Paise(1_200_000)
    # Nothing left over: it floors at the position's own margin, as isolated would.
    assert cross_backing_paise(
        equity_paise=Paise(2_500_000),
        other_margin_paise=Paise(2_300_000),
        own_margin_paise=Paise(100_000),
    ) == Paise(100_000)


def test_cross_reserve_rounds_up_so_the_wall_is_never_a_fraction_short() -> None:
    # 20% of 100,001 paise is 20,000.2; the reserve is 20,001, backing 80,000.
    assert cross_backing_paise(
        equity_paise=Paise(100_001), other_margin_paise=Paise(0), own_margin_paise=Paise(1)
    ) == Paise(80_000)
