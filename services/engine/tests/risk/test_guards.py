"""Revenge-trade guards (K2), spec acceptance tests 1 to 4.

The cooldown boundary is tested to the second, because "29:59 blocks and 30:00
passes" is the kind of rule that is usually off by one.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fortitude_core.money import Paise
from fortitude_engine.risk import check
from fortitude_engine.risk.guards import (
    FORCED_CLOSE_COUNTS_AS,
    classify_stopout,
    cooldown_ends_at,
    entries_blocked_by_guards,
    is_cooling_off,
    record_stopout,
)
from fortitude_engine.risk.types import GuardState
from fortitude_engine.testing import (
    START,
    context_for,
    draft_for,
    limits_for,
    spec_for,
)

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"))
LIMITS = limits_for()


# --- the cooldown ----------------------------------------------------------


def test_the_cooldown_blocks_at_29_59_and_passes_at_30_00() -> None:
    guard = GuardState(last_stop_at=START)
    assert is_cooling_off(guard, LIMITS, START + timedelta(minutes=29, seconds=59))
    assert not is_cooling_off(guard, LIMITS, START + timedelta(minutes=30))


def test_a_guard_with_no_stop_is_not_cooling() -> None:
    assert cooldown_ends_at(GuardState(), LIMITS) is None
    assert not is_cooling_off(GuardState(), LIMITS, START)


def test_a_longer_cooldown_is_honoured() -> None:
    guard = GuardState(last_stop_at=START)
    longer = limits_for(cooldown_after_stop_min=60)
    assert is_cooling_off(guard, longer, START + timedelta(minutes=45))


def test_the_cooldown_blocks_entries_through_the_engine() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(
            GOLD,
            now=START + timedelta(minutes=10),
            guard=GuardState(last_stop_at=START),
        ),
        "card_build",
    )
    assert "COOLDOWN_ACTIVE" in decision.codes
    assert decision.approvable is False


def test_the_cooldown_never_blocks_a_stop_a_target_or_a_close() -> None:
    decision = check(
        draft_for(GOLD, is_exit=True),
        context_for(GOLD, guard=GuardState(last_stop_at=START, stopouts_today=5)),
        "pre_send",
    )
    assert decision.passed


# --- the second stop-out --------------------------------------------------


def test_two_stop_outs_block_every_new_entry() -> None:
    assert entries_blocked_by_guards(GuardState(stopouts_today=2), LIMITS)
    assert not entries_blocked_by_guards(GuardState(stopouts_today=1), LIMITS)


def test_a_tightened_guard_blocks_after_one() -> None:
    assert entries_blocked_by_guards(
        GuardState(stopouts_today=1), limits_for(max_stopouts_per_day=1)
    )


def test_the_second_stop_out_blocks_manual_chart_and_strategy_entries() -> None:
    for owner in ("manual", "strategy_run", "agent"):
        decision = check(
            draft_for(GOLD, owner_kind=owner),
            context_for(GOLD, guard=GuardState(stopouts_today=2)),
            "card_build",
        )
        assert "TOO_MANY_STOPOUTS" in decision.codes, owner
        assert decision.approvable is False


# --- what counts as a stop-out -------------------------------------------


def test_a_stop_filled_at_a_loss_counts_once() -> None:
    event = classify_stopout(role="stop", liquidity="taker", realised_paise=Paise(-5_000))
    assert event.counts == 1
    assert event.is_stopout


def test_a_gap_fill_still_counts() -> None:
    # A gap is a stop fill at a worse price; it is the same event.
    event = classify_stopout(role="stop", liquidity="taker", realised_paise=Paise(-90_000))
    assert event.counts == 1


def test_a_protective_stop_placed_by_the_reconciler_counts() -> None:
    event = classify_stopout(
        role="protective_stop", liquidity="taker", realised_paise=Paise(-1_000)
    )
    assert event.counts == 1


def test_a_forced_close_counts_as_two() -> None:
    event = classify_stopout(role="close", liquidity="forced", realised_paise=Paise(-50_000))
    assert event.counts == FORCED_CLOSE_COUNTS_AS == 2


def test_a_stop_that_fills_in_profit_is_not_a_stop_out() -> None:
    event = classify_stopout(role="stop", liquidity="taker", realised_paise=Paise(2_000))
    assert event.counts == 0
    assert not event.is_stopout


def test_a_stop_at_breakeven_is_not_a_stop_out() -> None:
    assert classify_stopout(role="stop", liquidity="taker", realised_paise=Paise(0)).counts == 0


def test_a_target_fill_a_manual_close_and_an_entry_are_not_stop_outs() -> None:
    for role in ("target", "close", "entry"):
        event = classify_stopout(
            role=role,  # type: ignore[arg-type]
            liquidity="taker",
            realised_paise=Paise(-10_000),
        )
        assert event.counts == 0, role


# --- recording ------------------------------------------------------------


def test_recording_a_stop_out_sets_the_cooldown_and_the_count() -> None:
    guard = record_stopout(
        GuardState(),
        at=START,
        stopout=classify_stopout(role="stop", liquidity="taker", realised_paise=Paise(-1_000)),
    )
    assert guard.last_stop_at == START
    assert guard.stopouts_today == 1


def test_recording_a_non_stop_out_changes_nothing() -> None:
    before = GuardState(last_stop_at=None, stopouts_today=0)
    after = record_stopout(
        before,
        at=START,
        stopout=classify_stopout(role="target", liquidity="maker", realised_paise=Paise(5_000)),
    )
    assert after == before


def test_a_close_all_that_stops_two_positions_out_counts_each_fill() -> None:
    guard = GuardState()
    for _ in range(2):
        guard = record_stopout(
            guard,
            at=START,
            stopout=classify_stopout(role="stop", liquidity="taker", realised_paise=Paise(-1_000)),
        )
    assert guard.stopouts_today == 2
    assert entries_blocked_by_guards(guard, LIMITS)


def test_a_forced_close_alone_reaches_the_day_limit() -> None:
    guard = record_stopout(
        GuardState(),
        at=START,
        stopout=classify_stopout(role="close", liquidity="forced", realised_paise=Paise(-50_000)),
    )
    assert entries_blocked_by_guards(guard, LIMITS)
