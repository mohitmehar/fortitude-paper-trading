"""Confirm-each, automatic, card expiry and re-pricing (K4), spec tests 1 to 5."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from fortitude_engine.orders.approval import (
    DAILY_TTL_MINUTES,
    INTRADAY_TTL_MINUTES,
    automatic_is_unlocked,
    card_expires_at,
    card_ttl,
    is_quiet_hour,
    route_for,
    should_reprice,
)
from fortitude_engine.risk import check
from fortitude_engine.risk.types import Mandate
from fortitude_engine.testing import START, context_for, draft_for, spec_for

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"))


# --- expiry ---------------------------------------------------------------


def test_a_card_lasts_ten_minutes_intraday_and_sixty_for_a_daily_strategy() -> None:
    assert card_ttl("intraday") == timedelta(minutes=INTRADAY_TTL_MINUTES)
    assert card_ttl("daily") == timedelta(minutes=DAILY_TTL_MINUTES)
    assert card_expires_at(START, "intraday") == START + timedelta(minutes=10)
    assert card_expires_at(START, "daily") == START + timedelta(minutes=60)


# --- re-pricing -----------------------------------------------------------


def test_a_move_of_forty_nine_percent_of_the_stop_distance_passes() -> None:
    # Stop distance 100, so the trigger is a move of more than 50.
    assert not should_reprice(price_now=D("2049"), price_at_build=D("2000"), stop_distance=D("100"))


def test_a_move_of_fifty_one_percent_re_prices() -> None:
    assert should_reprice(price_now=D("2051"), price_at_build=D("2000"), stop_distance=D("100"))


def test_exactly_half_the_stop_distance_is_not_a_re_price() -> None:
    assert not should_reprice(price_now=D("2050"), price_at_build=D("2000"), stop_distance=D("100"))


def test_a_move_the_other_way_re_prices_too() -> None:
    assert should_reprice(price_now=D("1940"), price_at_build=D("2000"), stop_distance=D("100"))


def test_a_zero_stop_distance_never_re_prices() -> None:
    assert not should_reprice(price_now=D("2100"), price_at_build=D("2000"), stop_distance=D("0"))


# --- quiet hours ----------------------------------------------------------


def test_quiet_hours_are_twenty_three_to_seven_in_his_clock() -> None:
    # 18:00 UTC is 23:30 IST.
    assert is_quiet_hour(START.replace(hour=18, minute=0))
    # 01:00 UTC is 06:30 IST, still quiet.
    assert is_quiet_hour(START.replace(hour=1, minute=0))
    # 04:00 UTC is 09:30 IST, not quiet.
    assert not is_quiet_hour(START.replace(hour=4, minute=0))
    # 16:00 UTC is 21:30 IST, not quiet.
    assert not is_quiet_hour(START.replace(hour=16, minute=0))


# --- the automatic unlock -------------------------------------------------


def test_five_confirmed_trades_unlock_automatic() -> None:
    assert automatic_is_unlocked(confirmed_trades=5, days_in_confirm_each=0, breaches=0)
    assert not automatic_is_unlocked(confirmed_trades=4, days_in_confirm_each=0, breaches=0)


def test_seven_days_need_at_least_one_confirmed_trade() -> None:
    # Spec Discuss 1: seven days with zero trades proves nothing.
    assert not automatic_is_unlocked(confirmed_trades=0, days_in_confirm_each=7, breaches=0)
    assert automatic_is_unlocked(confirmed_trades=1, days_in_confirm_each=7, breaches=0)
    assert not automatic_is_unlocked(confirmed_trades=1, days_in_confirm_each=6, breaches=0)


def test_any_breach_keeps_automatic_locked() -> None:
    assert not automatic_is_unlocked(confirmed_trades=9, days_in_confirm_each=30, breaches=1)


# --- routing --------------------------------------------------------------


def passing():  # type: ignore[no-untyped-def]
    return check(draft_for(GOLD), context_for(GOLD), "card_build")


def test_a_clean_card_in_confirm_each_needs_his_slide() -> None:
    route = route_for(passing(), mode="confirm_each")
    assert route.kind == "needs_slide"
    assert route.reaches_the_venue_now is False


def test_a_clean_card_in_automatic_goes_straight_through() -> None:
    route = route_for(passing(), mode="automatic")
    assert route.kind == "straight_through"
    assert route.reaches_the_venue_now


def test_anything_he_started_himself_always_carries_his_slide() -> None:
    route = route_for(passing(), mode="automatic", source_needs_slide=True)
    assert route.kind == "needs_slide"


def test_a_trade_beyond_a_mandate_becomes_a_one_off_confirm_naming_it() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, mandate=Mandate(instrument_ids=frozenset({uuid4()}))),
        "card_build",
    )
    route = route_for(decision, mode="automatic")
    assert route.kind == "one_off_confirm"
    assert route.guardrail == "OUTSIDE_MANDATE_INSTRUMENT"


def test_a_count_over_its_limit_becomes_a_one_off_confirm() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, open_positions=3), "card_build")
    route = route_for(decision, mode="automatic")
    assert route.kind == "one_off_confirm"
    assert route.guardrail == "TOO_MANY_OPEN_POSITIONS"


def test_a_hard_limit_blocks_outright_in_automatic() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, market_open=False), "card_build")
    route = route_for(decision, mode="automatic")
    assert route.kind == "blocked"
    assert route.guardrail is None
    assert route.reason == "MARKET_SHUT"


def test_a_no_stop_card_is_never_routed_anywhere_but_blocked() -> None:
    decision = check(draft_for(GOLD, stop=None), context_for(GOLD), "card_build")
    assert route_for(decision, mode="automatic").kind == "blocked"
    assert route_for(decision, mode="confirm_each").kind == "blocked"
