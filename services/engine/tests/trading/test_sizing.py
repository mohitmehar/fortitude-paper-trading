"""Option A: the stop from sign-up, placed by the position he chose.

The rupees at the stop are fixed (his per-trade limit). He picks capital and
leverage; their product is the position, and the stop sits where losing the
fixed rupees on that position puts it. These are the pure parts: where the
stop and the target go, and how far away they are.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_engine.trading.sizing import (
    TARGET_MULTIPLES,
    distance_pct,
    stop_for_position,
    target_from_multiple,
)

D = Decimal
TICK = D("0.1")


def test_stop_is_the_rupees_at_risk_over_the_position() -> None:
    # Rs 1,000 at risk on a Rs 40,000 position: 2.5% away. Gold at 4,000.
    stop = stop_for_position(
        entry=D(4000), side="long", risk_paise=100_000, position_paise=4_000_000, tick=TICK
    )
    assert stop == D("3900.0")
    assert distance_pct(D(4000), stop) == D("2.5000")


def test_a_bigger_position_puts_the_stop_closer() -> None:
    near = stop_for_position(
        entry=D(4000), side="long", risk_paise=100_000, position_paise=10_000_000, tick=TICK
    )
    far = stop_for_position(
        entry=D(4000), side="long", risk_paise=100_000, position_paise=2_000_000, tick=TICK
    )
    assert far < near < D(4000)


def test_a_sell_puts_the_stop_above() -> None:
    stop = stop_for_position(
        entry=D(4000), side="short", risk_paise=100_000, position_paise=4_000_000, tick=TICK
    )
    assert stop == D("4100.0")


def test_the_stop_rounds_away_from_the_entry() -> None:
    # 4,000 x 1/3% = 13.333...: a buy's stop goes to 3,986.6, a sell's to 4,013.4,
    # each a hair further, so the engine sizes down rather than up.
    long_stop = stop_for_position(
        entry=D(4000), side="long", risk_paise=100_000, position_paise=30_000_000, tick=TICK
    )
    short_stop = stop_for_position(
        entry=D(4000), side="short", risk_paise=100_000, position_paise=30_000_000, tick=TICK
    )
    assert long_stop == D("3986.6")
    assert short_stop == D("4013.4")


def test_no_stop_when_the_risk_is_the_whole_position() -> None:
    # A buy would need a stop at or below zero: there is no such price.
    assert (
        stop_for_position(
            entry=D(4000), side="long", risk_paise=500_000, position_paise=500_000, tick=TICK
        )
        is None
    )


@pytest.mark.parametrize("risk,position", [(0, 1_000_000), (100_000, 0), (-1, 1_000_000)])
def test_nonsense_inputs_give_no_stop(risk: int, position: int) -> None:
    assert (
        stop_for_position(
            entry=D(4000), side="long", risk_paise=risk, position_paise=position, tick=TICK
        )
        is None
    )


@pytest.mark.parametrize("multiple,expected", [("1.5", "4150.0"), ("2", "4200.0"), ("3", "4300.0")])
def test_target_is_a_multiple_of_the_stop_distance(multiple: str, expected: str) -> None:
    target = target_from_multiple(
        entry=D(4000), stop=D(3900), side="long", multiple=D(multiple), tick=TICK
    )
    assert target == D(expected)


def test_a_sells_target_is_below_and_rounds_toward_the_entry() -> None:
    # 1.5 x 13.35 = 20.025 below 4,000 is 3,979.975, off the tick: a sell's
    # target rounds up, toward the entry, so it never promises more.
    target = target_from_multiple(
        entry=D(4000), stop=D("4013.35"), side="short", multiple=D("1.5"), tick=TICK
    )
    assert target == D("3980.0")


def test_only_the_three_offered_multiples() -> None:
    assert (D("1.5"), D(2), D(3)) == TARGET_MULTIPLES


def test_distance_is_four_places_and_unsigned() -> None:
    assert distance_pct(D(3000), D(3010)) == D("0.3333")
    assert distance_pct(D(3000), D(2990)) == D("0.3333")
