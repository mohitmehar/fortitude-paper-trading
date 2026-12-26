"""What an open trade loses if its stop fills, and what the account loses if all do.

The Home money card ("If every stop hit") and the Positions rows ("₹40 from
your stop") read these. The number has to be the card's own: a trade that
filled exactly as its card said shows exactly the card's "most you can lose".
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_core.money import Paise
from fortitude_engine.contracts import loss_per_contract_usd
from fortitude_engine.risk.cardbuild import build_card
from fortitude_engine.risk.checks import size_the_trade
from fortitude_engine.risk.stoprisk import (
    at_risk_if_all_stops_hit_paise,
    distance_to_stop_paise,
    loss_at_stop_paise,
)
from fortitude_engine.testing import TEST_USER, context_for, spec_for

D = Decimal
SPEC = spec_for("GOLD")
FX = D("84")
FUNDING = D("0.0001")


def card(**kw: object):  # type: ignore[no-untyped-def]
    ctx = context_for(SPEC, funding_rate=FUNDING, fx_rate=FX)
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


def loss(**kw: object) -> Paise:
    args: dict[str, object] = {
        "side": "long",
        "contracts": 5,
        "entry": D("2000"),
        "stop": D("1990"),
        "spec": SPEC,
        "hold_days": D(1),
        "funding_rate": FUNDING,
        "fx_rate": FX,
    }
    args.update(kw)
    return loss_at_stop_paise(**args)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("side", "entry", "stop", "hold"),
    [
        ("long", D("2000"), D("1990"), D(1)),
        ("short", D("2000"), D("2012.5"), D(1)),
        ("long", D("2000"), D("1985"), D(3)),
    ],
)
def test_a_trade_filled_as_its_card_said_shows_the_cards_most_you_can_lose(
    side: str, entry: Decimal, stop: Decimal, hold: Decimal
) -> None:
    built = card(side=side, entry=entry, stop=stop, hold_days=hold)
    assert built.figures.contracts > 0
    shown = loss(
        side=side,
        contracts=built.figures.contracts,
        entry=entry,
        stop=stop,
        hold_days=hold,
    )
    assert shown == built.figures.max_loss_paise


def test_it_carries_both_fees_their_gst_and_the_funding_and_rounds_up_to_the_rupee() -> None:
    per_contract = loss_per_contract_usd(
        entry=D("2000"), stop=D("1990"), spec=SPEC, hold_days=D(1), funding_rate=FUNDING
    )
    price_only = D("10") * SPEC.contract_value * 5 * FX * 100  # paise, no costs
    shown = int(loss())
    assert shown > int(price_only)  # costs are in
    assert shown % 100 == 0  # whole rupees
    exact = per_contract * 5 * FX * 100
    assert exact <= shown < exact + 100  # rounded up, by less than a rupee


def test_a_partly_filled_entry_is_counted_on_the_contracts_actually_held() -> None:
    built = card()
    whole = built.figures.contracts
    assert whole >= 3
    part = loss(contracts=2)
    sizing = size_the_trade(built.draft, context_for(SPEC, funding_rate=FUNDING, fx_rate=FX))
    assert sizing is not None
    # Two contracts lose two contracts' worth, never the full card's figure.
    assert int(part) < int(built.figures.max_loss_paise)
    assert int(part) <= 2 * int(sizing.loss_per_contract_paise) + 100
    assert int(part) >= 2 * int(sizing.loss_per_contract_paise) - 100


def test_cross_and_isolated_cards_show_the_same_loss_at_stop() -> None:
    iso = card(margin_mode="isolated")
    crs = card(margin_mode="cross")
    assert iso.figures.max_loss_paise == crs.figures.max_loss_paise
    # loss_at_stop takes no margin mode at all: only the forced close moves.
    assert loss(contracts=iso.figures.contracts) == loss(contracts=crs.figures.contracts)
    assert loss(contracts=iso.figures.contracts) == iso.figures.max_loss_paise


def test_a_stop_moved_past_entry_locks_a_gain_and_the_gain_rounds_down() -> None:
    locked = loss(stop=D("2050"), contracts=10)
    assert int(locked) < 0  # the stop now books a profit
    assert int(locked) % 100 == 0
    # 50 x 0.01 x 10 x 84 = ₹420 gross; costs come off it, so less than that.
    assert int(locked) > -42_000


def test_a_stop_at_entry_still_loses_the_costs() -> None:
    at_entry = loss(stop=D("2000"))
    assert int(at_entry) > 0


def test_distance_to_stop_is_the_rupee_move_from_mark_to_stop_rounded_toward_the_stop() -> None:
    # 3 contracts x 0.01 x (2001.5 - 1990) x 84 = ₹28.98 -> 2898 paise exactly.
    assert distance_to_stop_paise(
        side="long", contracts=3, mark=D("2001.5"), stop=D("1990"), spec=SPEC, fx_rate=FX
    ) == Paise(2898)
    # A short: the stop is above.
    assert distance_to_stop_paise(
        side="short", contracts=3, mark=D("2001.5"), stop=D("2010"), spec=SPEC, fx_rate=FX
    ) == Paise(2142)
    # An inexact figure rounds down: never further from the stop than the truth.
    got = distance_to_stop_paise(
        side="long", contracts=1, mark=D("2000.003"), stop=D("1990"), spec=SPEC, fx_rate=FX
    )
    assert got == Paise(840)  # 840.252 paise


def test_a_mark_already_through_the_stop_is_a_negative_distance() -> None:
    got = distance_to_stop_paise(
        side="long", contracts=1, mark=D("1989"), stop=D("1990"), spec=SPEC, fx_rate=FX
    )
    assert int(got) < 0


def test_the_account_figure_adds_the_losses_and_a_locked_gain_never_offsets_one() -> None:
    assert at_risk_if_all_stops_hit_paise([Paise(50_000), Paise(62_000)]) == Paise(112_000)
    assert at_risk_if_all_stops_hit_paise([Paise(50_000), Paise(-30_000)]) == Paise(50_000)
    assert at_risk_if_all_stops_hit_paise([]) == Paise(0)


def test_one_unknown_loss_makes_the_account_figure_unknown_rather_than_smaller() -> None:
    assert at_risk_if_all_stops_hit_paise([Paise(50_000), None]) is None
