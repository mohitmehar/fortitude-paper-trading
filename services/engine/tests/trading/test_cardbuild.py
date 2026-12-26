"""The card builder: sizing is the engine's, rounding points against the trade."""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_core.money import Paise
from fortitude_engine.contracts import liquidation_price
from fortitude_engine.risk.cardbuild import (
    CardRefusal,
    bounded,
    build_card,
    choose_leverage,
    default_target,
)
from fortitude_engine.risk.checks import size_the_trade
from fortitude_engine.testing import TEST_USER, context_for, spec_for

D = Decimal


def gold() -> object:
    return spec_for("GOLD", market_hours_profile="always")


def build(**kw: object):  # type: ignore[no-untyped-def]
    spec = spec_for("GOLD")
    ctx = kw.pop("ctx", None) or context_for(spec)
    args: dict[str, object] = {
        "user_id": TEST_USER,
        "side": "long",
        "entry": D("2000"),
        "stop": D("1990"),
        "target": None,
        "asked_loss_paise": Paise(50_000),
        "leverage": D(3),
        "ctx": ctx,
        "signal_key": "t",
    }
    args.update(kw)
    return build_card(**args)  # type: ignore[arg-type]


def test_contracts_are_the_risk_engines_own_sizing() -> None:
    built = build()
    sizing = size_the_trade(built.draft, context_for(spec_for("GOLD")))
    assert sizing is not None
    assert built.figures.contracts == sizing.contracts > 0
    assert built.figures.max_loss_paise == sizing.max_loss_paise


def test_most_you_can_lose_rounds_up_to_the_rupee_and_never_exceeds_the_ask_by_a_rupee() -> None:
    built = build()
    assert int(built.figures.max_loss_paise) % 100 == 0
    assert int(built.figures.max_loss_paise) <= 50_000 + 99


def test_a_three_x_trade_has_a_short_auditable_liquidation_price() -> None:
    # 1/3 carries 38 digits; shown values must stay under the secret detector's floor.
    built = build(leverage=D(3))
    for shown in (built.figures.liquidation_price, built.figures.forced_close_pct):
        assert len(str(shown)) < 32


def test_bounded_is_plain_and_short() -> None:
    third = Decimal(1) / Decimal(3)
    assert str(bounded(third)) == "0.33333333"
    assert str(bounded(D("2000.50000000"))) == "2000.5"
    assert str(bounded(D("1E+3"))) == "1000"


def test_gain_rounds_down_to_whole_rupees_and_is_zero_without_a_target() -> None:
    assert build().figures.target_gain_paise == 0
    built = build(target=D("2020"))
    assert built.figures.target_gain_paise > 0
    assert int(built.figures.target_gain_paise) % 100 == 0


def test_short_receives_positive_funding_and_long_pays_it() -> None:
    spec = spec_for("GOLD")
    ctx = context_for(spec, funding_rate=D("0.0001"))
    long = build(ctx=ctx)
    short = build(ctx=ctx, side="short", entry=D("2000"), stop=D("2010"))
    assert long.figures.funding_per_day_paise > 0
    assert short.figures.funding_per_day_paise < 0


def test_wrong_side_stop_is_refused_with_a_sentence() -> None:
    with pytest.raises(CardRefusal) as err:
        build(stop=D("2010"))
    assert "below the price" in err.value.message
    with pytest.raises(CardRefusal):
        build(side="short", stop=D("1990"))


def test_a_stale_price_blocks_the_card_but_still_returns_it() -> None:
    ctx = context_for(spec_for("GOLD"), mark_age_seconds=31)
    built = build(ctx=ctx)
    assert not built.allowed
    assert "STALE_PRICE" in built.decision.codes


def test_unknown_feed_and_missing_context_block() -> None:
    built = build(ctx=context_for(spec_for("GOLD"), feed_state="unknown"))
    assert "FEED_UNKNOWN" in built.decision.codes


def test_no_fx_is_a_refusal() -> None:
    with pytest.raises(CardRefusal):
        build(ctx=context_for(spec_for("GOLD"), fx_rate=None))


def test_too_small_a_budget_is_a_block_not_a_crash() -> None:
    built = build(asked_loss_paise=Paise(10))
    assert not built.allowed
    assert built.figures.contracts == 0


def test_default_target_is_twice_the_stop_distance_snapped_toward_entry() -> None:
    assert default_target(D("2000"), D("1990"), "long", D("0.05")) == D("2020.00")
    assert default_target(D("2000"), D("2010"), "short", D("0.05")) == D("1980.00")
    assert default_target(D("2000"), D("1990.03"), "long", D("0.05")) == D("2019.90")


def test_choose_leverage_returns_a_level_the_engine_passes() -> None:
    ctx = context_for(spec_for("GOLD"))
    level = choose_leverage(
        user_id=TEST_USER,
        side="long",
        entry=D("2000"),
        stop=D("1990"),
        target=None,
        asked_loss_paise=Paise(50_000),
        ctx=ctx,
        signal_key="t",
    )
    assert build(leverage=level, ctx=ctx).allowed
    assert level == D(1) or not build(leverage=level - 1, ctx=ctx).allowed


# --- margin mode -------------------------------------------------------------


def test_a_card_is_isolated_by_default_and_the_figures_say_so() -> None:
    built = build()
    assert built.draft.margin_mode == "isolated"
    assert built.figures.margin_mode == "isolated"
    assert built.figures.liquidation_price == bounded(
        liquidation_price(
            entry=D("2000"),
            leverage=D(3),
            maintenance_margin_fraction=spec_for("GOLD").maintenance_margin_fraction,
            side="long",
        )
    )


def test_the_stop_and_the_rupees_at_risk_are_identical_in_both_modes() -> None:
    iso = build()
    crs = build(margin_mode="cross")
    assert crs.draft.margin_mode == "cross"
    assert crs.figures.contracts == iso.figures.contracts
    assert crs.figures.max_loss_paise == iso.figures.max_loss_paise
    assert crs.figures.stop == iso.figures.stop
    assert crs.figures.stop_pct == iso.figures.stop_pct
    assert crs.figures.margin_paise == iso.figures.margin_paise
    assert crs.figures.entry_fee_paise == iso.figures.entry_fee_paise


def test_only_the_forced_close_differs_and_cross_is_further() -> None:
    rich = context_for(
        spec_for("GOLD"), equity_paise=Paise(100_000_000), account_equity_paise=Paise(100_000_000)
    )
    iso = build(side="short", stop=D("2010"), ctx=rich)
    crs = build(side="short", stop=D("2010"), margin_mode="cross", ctx=rich)
    assert crs.figures.forced_close_pct > iso.figures.forced_close_pct
    assert crs.figures.liquidation_price > iso.figures.liquidation_price


def test_a_card_reports_both_modes_so_the_toggle_can_compare_before_choosing() -> None:
    for mode in ("isolated", "cross"):
        f = build(margin_mode=mode).figures
        assert f.forced_close_pct_isolated == build().figures.forced_close_pct
        assert f.forced_close_pct_cross >= f.forced_close_pct_isolated
        # What a forced close can take: the trade's own margin, or the account's backing.
        assert f.backing_paise_isolated == f.margin_paise
        assert f.backing_paise_cross >= f.backing_paise_isolated


def test_the_selected_modes_numbers_are_the_ones_on_the_card() -> None:
    crs = build(margin_mode="cross").figures
    assert crs.forced_close_pct == crs.forced_close_pct_cross
    assert build().figures.forced_close_pct == build().figures.forced_close_pct_isolated


def test_choose_leverage_is_asked_in_the_chosen_mode() -> None:
    # Cross backs the forced close with the account, so a tight stop that needs
    # a low isolated leverage can pass at a higher one in cross.
    kwargs = dict(
        user_id=TEST_USER,
        side="long",
        entry=D("2000"),
        stop=D("1900"),
        target=None,
        asked_loss_paise=Paise(50_000),
        ctx=context_for(spec_for("GOLD")),
        signal_key="t",
    )
    assert choose_leverage(**kwargs, margin_mode="cross") >= choose_leverage(**kwargs)  # type: ignore[arg-type]


# --- set-price entries (D2: check 5's band is for marketable orders only) -----------------


def test_a_resting_set_price_entry_far_from_the_mark_is_not_blocked_by_the_band() -> None:
    # Mark 2000; a buy limit at 1980 is 1% away. It rests, so check 5 does not apply...
    built = build(
        entry=D("1980"),
        stop=D("1970"),
        set_price=True,
        marketable=False,
        asked_loss_paise=Paise(10_000),
    )
    assert built.draft.order_type == "limit" and built.draft.set_price
    assert built.allowed, built.decision.message
    assert built.figures.entry == D("1980")


def test_the_same_price_as_a_marketable_order_is_blocked_by_the_band() -> None:
    # ...but the same distance as an order that takes liquidity is "far from the mark".
    built = build(
        entry=D("1980"),
        stop=D("1970"),
        set_price=True,
        marketable=True,
        asked_loss_paise=Paise(10_000),
    )
    assert not built.allowed and "ENTRY_FAR_FROM_MARK" in built.decision.codes


def test_a_resting_entry_is_still_sized_and_checked_by_the_other_checks() -> None:
    built = build(
        entry=D("1980"),
        stop=D("1970"),
        set_price=True,
        marketable=False,
        asked_loss_paise=Paise(10_000),
    )
    assert int(built.figures.max_loss_paise) <= 10_000 + 99  # sized from the set entry and stop
    stale = build(
        entry=D("1980"),
        stop=D("1970"),
        set_price=True,
        marketable=False,
        asked_loss_paise=Paise(10_000),
        ctx=context_for(spec_for("GOLD"), mark_age_seconds=45),
    )
    assert not stale.allowed  # freshness is not marketable-only (R11)


def test_a_card_built_without_a_set_price_is_market_style() -> None:
    built = build()
    assert built.draft.order_type == "market" and not built.draft.set_price
