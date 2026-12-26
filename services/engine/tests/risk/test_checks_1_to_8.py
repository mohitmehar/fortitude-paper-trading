"""The eight risk checks (K3), one block case and one pass-by-one-unit case each.

Spec acceptance test 1 for K3, and PRD test 6. ``docs/DECISIONS.md`` D2 is the
authority for what each check means and for which blocks are approvable, so
every assertion here traces to D2 rather than to the PRD's one-line summary.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from fortitude_core.money import Paise
from fortitude_engine.risk import check
from fortitude_engine.risk.types import GuardState, Mandate
from fortitude_engine.testing import (
    DEFAULT_BUDGET_PAISE,
    START,
    TEST_USER,
    context_for,
    draft_for,
    limits_for,
    spec_for,
)

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))


def codes(**kwargs: object) -> tuple[str, ...]:
    """Run the engine and return the reason codes that blocked."""
    draft = draft_for(GOLD, **kwargs.pop("draft", {}))  # type: ignore[arg-type]
    context = context_for(GOLD, **kwargs.pop("context", {}))  # type: ignore[arg-type]
    phase = kwargs.pop("phase", "card_build")
    assert not kwargs, f"unexpected keyword: {sorted(kwargs)}"
    return check(draft, context, phase).codes  # type: ignore[arg-type]


def test_nothing_wrong_passes_every_check() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD), "card_build")
    assert decision.passed, decision.codes
    assert decision.message is None
    assert len(decision.results) >= 9  # the gates plus the eight checks


# --- the gates --------------------------------------------------------------


def test_stop_engaged_blocks_everything_and_is_never_approvable() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, stopped=True), "card_build")
    assert "STOPPED" in decision.codes
    assert decision.approvable is False
    assert "paused by stop" in (decision.message or "").lower()


def test_expired_limits_block() -> None:
    expired = limits_for(expires_at=START - timedelta(seconds=1))
    assert "LIMITS_EXPIRED" in codes(context={"limits": expired})
    live = limits_for(expires_at=START + timedelta(seconds=1))
    assert "LIMITS_EXPIRED" not in codes(context={"limits": live})


def test_an_unknown_feed_state_blocks_a_new_entry() -> None:
    assert "FEED_UNKNOWN" in codes(context={"feed_state": "unknown"})
    assert "FEED_UNKNOWN" not in codes(context={"feed_state": "live"})


def test_a_missing_risk_context_blocks_a_new_entry() -> None:
    decision = check(draft_for(GOLD), None, "card_build")
    assert decision.passed is False
    assert "NO_RISK_CONTEXT" in decision.codes
    assert decision.approvable is False


def test_a_missing_fx_figure_blocks() -> None:
    assert "NO_FX" in codes(context={"fx_rate": None})


def test_a_strategy_that_has_not_passed_the_robustness_gate_blocks() -> None:
    assert "ROBUSTNESS_GATE_NOT_PASSED" in codes(context={"robustness_passed": False})


# --- R11: nothing ever blocks an exit --------------------------------------


def test_an_exit_is_never_blocked_however_bad_the_context() -> None:
    decision = check(
        draft_for(GOLD, is_exit=True, stop=None),
        context_for(
            GOLD,
            stopped=True,
            feed_state="unknown",
            fx_rate=None,
            market_open=False,
            mark_age_seconds=9_999,
            guard=GuardState(last_stop_at=START, stopouts_today=9),
            open_positions=99,
            entries_today=99,
        ),
        "pre_send",
    )
    assert decision.passed, decision.codes
    assert decision.codes == ()


def test_an_exit_is_not_blocked_even_with_no_risk_context() -> None:
    decision = check(draft_for(GOLD, is_exit=True), None, "pre_send")
    assert decision.passed


# --- check 1: instrument, hours, owner, cooldown ---------------------------


def test_an_unlisted_instrument_blocks() -> None:
    unlisted = spec_for("SILVER", listed=False)
    decision = check(draft_for(unlisted), context_for(unlisted), "card_build")
    assert "NOT_LISTED" in decision.codes


def test_a_shut_market_blocks_a_new_entry_and_cannot_be_approved() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, market_open=False), "card_build")
    assert "MARKET_SHUT" in decision.codes
    assert decision.approvable is False
    assert "shut" in (decision.message or "")


def test_another_owner_on_the_instrument_blocks() -> None:
    other = uuid4()
    assert "WRONG_OWNER" in codes(
        context={"instrument_owner": ("strategy_run", other)},
        draft={"owner_kind": "manual", "owner_id": None},
    )
    assert "WRONG_OWNER" not in codes(context={"instrument_owner": ("manual", None)})


def test_a_position_we_did_not_open_blocks_the_instrument() -> None:
    assert "FOREIGN_POSITION" in codes(context={"position_is_foreign": True})


def test_the_cooldown_blocks_at_29_59_and_passes_at_30_00() -> None:
    stopped_at = START - timedelta(minutes=29, seconds=59)
    assert "COOLDOWN_ACTIVE" in codes(context={"guard": GuardState(last_stop_at=stopped_at)})
    just_over = START - timedelta(minutes=30)
    assert "COOLDOWN_ACTIVE" not in codes(context={"guard": GuardState(last_stop_at=just_over)})


def test_a_cooldown_block_can_never_be_approved() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, guard=GuardState(last_stop_at=START - timedelta(minutes=1))),
        "card_build",
    )
    assert decision.approvable is False


def test_an_instrument_outside_a_mandate_is_approvable_as_a_one_off() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, mandate=Mandate(instrument_ids=frozenset({uuid4()}))),
        "card_build",
    )
    assert "OUTSIDE_MANDATE_INSTRUMENT" in decision.codes
    assert decision.approvable is True


def test_an_instrument_inside_the_mandate_passes() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, mandate=Mandate(instrument_ids=frozenset({GOLD.instrument_id}))),
        "card_build",
    )
    assert decision.passed, decision.codes


# --- check 2: size and the per-trade limit (D2) ----------------------------


def test_a_trade_with_no_stop_is_a_hard_block() -> None:
    decision = check(draft_for(GOLD, stop=None), context_for(GOLD), "card_build")
    assert "NO_STOP" in decision.codes
    assert decision.approvable is False


def test_risk_above_the_per_trade_limit_blocks_and_passes_at_the_limit() -> None:
    # 2% of Rs 25,000 is Rs 500.
    assert "OVER_PER_TRADE_LIMIT" in codes(draft={"max_loss_paise": Paise(50_100)})
    assert "OVER_PER_TRADE_LIMIT" not in codes(draft={"max_loss_paise": Paise(50_000)})


def test_a_trade_that_cannot_reach_one_contract_blocks() -> None:
    assert "BELOW_MIN_SIZE" in codes(draft={"max_loss_paise": Paise(100)})


def test_the_smallest_possible_trade_above_the_limit_blocks() -> None:
    # One contract of this instrument loses far more than Rs 500 at the stop.
    chunky = spec_for("TSLA", contract_value=D("1"))
    decision = check(draft_for(chunky), context_for(chunky), "card_build")
    assert "OVER_PER_TRADE_LIMIT" in decision.codes
    assert decision.approvable is False


def test_the_sizing_is_reported_so_the_card_builder_uses_the_same_number() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD), "card_build")
    assert decision.sized_contracts == 5
    assert decision.max_loss_paise is not None
    assert int(decision.max_loss_paise) <= 50_000


def test_a_size_beyond_a_mandate_is_approvable() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, mandate=Mandate(max_size_contracts=2)),
        "card_build",
    )
    assert "OUTSIDE_MANDATE_SIZE" in decision.codes
    assert decision.approvable is True


# --- check 3: leverage and the forced-close distance -----------------------


def test_leverage_above_five_blocks_and_five_passes() -> None:
    assert "LEVERAGE_ABOVE_CAP" in codes(draft={"leverage": D(6)})
    assert "LEVERAGE_ABOVE_CAP" not in codes(draft={"leverage": D(5)})


def test_a_tightened_leverage_limit_is_enforced() -> None:
    assert "LEVERAGE_ABOVE_CAP" in codes(
        draft={"leverage": D(3)}, context={"limits": limits_for(max_leverage=D(2))}
    )


def test_a_forced_close_nearer_than_three_stop_distances_blocks() -> None:
    # At 5x the forced close sits 390 away from an entry of 2000; a stop 140
    # away needs 420.
    assert "FORCED_CLOSE_TOO_NEAR" in codes(
        draft={"leverage": D(5), "stop": D("1860"), "max_loss_paise": Paise(50_000)}
    )
    # 130 away needs exactly 390, which is not nearer.
    assert "FORCED_CLOSE_TOO_NEAR" not in codes(
        draft={"leverage": D(5), "stop": D("1870"), "max_loss_paise": Paise(50_000)}
    )


def test_a_forced_close_block_can_never_be_approved() -> None:
    decision = check(
        draft_for(GOLD, leverage=D(5), stop=D("1860")), context_for(GOLD), "card_build"
    )
    assert decision.approvable is False


def test_no_leverage_that_fits_both_the_buffer_and_the_margin_blocks() -> None:
    # A 200-wide stop caps leverage at 3x for the buffer; an equity of Rs 3,000
    # needs at least 4x for the 20% spare. Nothing fits.
    decision = check(
        draft_for(
            GOLD,
            stop=D("1800"),
            leverage=D(3),
            size_contracts=5,
            max_loss_paise=Paise(200_000),
        ),
        context_for(
            GOLD,
            limits=limits_for(budget_paise=Paise(10_000_000)),
            equity_paise=Paise(300_000),
            account_equity_paise=Paise(300_000),
        ),
        "card_build",
    )
    assert "NO_LEVERAGE_FITS" in decision.codes
    [sentence] = [r.message for r in decision.results if r.reason_code == "NO_LEVERAGE_FITS"]
    # One plain sentence, with the one thing he can do about it.
    assert sentence is not None and sentence.count(".") == 1 and sentence.endswith(".")
    assert "risk less" in sentence


def test_leverage_beyond_a_mandate_is_approvable() -> None:
    decision = check(
        draft_for(GOLD, leverage=D(3)),
        context_for(GOLD, mandate=Mandate(max_leverage=D(2))),
        "card_build",
    )
    assert "OUTSIDE_MANDATE_LEVERAGE" in decision.codes
    assert decision.approvable is True


# --- check 4: margin with 20% spare of equity (D2) -------------------------


def test_margin_that_leaves_under_twenty_percent_of_equity_free_blocks() -> None:
    # 5 contracts at 3x on a 2000 entry is $33.34 of margin, about Rs 2,800.
    # On Rs 3,000 of equity that leaves nothing like 20% spare.
    assert "INSUFFICIENT_FREE_MARGIN" in codes(
        context={"equity_paise": Paise(300_000), "account_equity_paise": Paise(300_000)}
    )


def test_twenty_percent_spare_of_equity_passes() -> None:
    assert "INSUFFICIENT_FREE_MARGIN" not in codes(
        context={"equity_paise": Paise(DEFAULT_BUDGET_PAISE)}
    )


def test_margin_already_locked_counts_against_the_spare() -> None:
    assert "INSUFFICIENT_FREE_MARGIN" in codes(
        context={
            "equity_paise": Paise(DEFAULT_BUDGET_PAISE),
            "locked_margin_paise": Paise(2_200_000),
        }
    )


def test_in_flight_margin_counts_against_the_spare() -> None:
    assert "INSUFFICIENT_FREE_MARGIN" in codes(
        context={
            "equity_paise": Paise(DEFAULT_BUDGET_PAISE),
            "in_flight_margin_paise": Paise(2_200_000),
        }
    )


def test_the_margin_message_names_both_rupee_figures() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, equity_paise=Paise(300_000), account_equity_paise=Paise(300_000)),
        "card_build",
    )
    margin = next(r for r in decision.blocking if r.reason_code == "INSUFFICIENT_FREE_MARGIN")
    assert margin.message is not None
    assert "₹" in margin.message


# --- check 5: entry near mark, price fresh (D2) ----------------------------


def test_a_marketable_entry_more_than_half_a_percent_from_mark_blocks() -> None:
    assert "ENTRY_FAR_FROM_MARK" in codes(draft={"marketable": True}, context={"mark": D("1980")})


def test_a_marketable_entry_inside_the_band_passes() -> None:
    assert "ENTRY_FAR_FROM_MARK" not in codes(
        draft={"marketable": True}, context={"mark": D("1992")}
    )


def test_exactly_half_a_percent_is_not_a_block() -> None:
    # The band is |entry - mark| / mark, so 0.5% of a 2000 mark is 10.
    assert "ENTRY_FAR_FROM_MARK" not in codes(
        draft={"entry": D("2010"), "marketable": True}, context={"mark": D("2000")}
    )
    assert "ENTRY_FAR_FROM_MARK" in codes(
        draft={"entry": D("2010.05"), "marketable": True}, context={"mark": D("2000")}
    )


def test_a_resting_limit_entry_is_exempt_from_the_band() -> None:
    # D2: the 0.5% band applies to marketable orders only. A chart-dragged
    # entry far from the market is still sized and checked by the other seven.
    decision = check(
        draft_for(GOLD, marketable=False, entry=D("1800"), stop=D("1700")),
        context_for(GOLD, mark=D("2000")),
        "card_build",
    )
    assert "ENTRY_FAR_FROM_MARK" not in decision.codes


def test_a_price_thirty_seconds_old_blocks_and_twenty_nine_passes() -> None:
    assert "STALE_PRICE" in codes(context={"mark_age_seconds": 30})
    assert "STALE_PRICE" not in codes(context={"mark_age_seconds": 29})


def test_a_price_over_ten_seconds_old_is_flagged_but_not_blocked() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, mark_age_seconds=11), "card_build")
    assert "STALE_PRICE" not in decision.codes
    price_check = next(r for r in decision.results if r.check == 5)
    assert price_check.values["stale_warning"] == "true"


def test_a_missing_mark_blocks() -> None:
    assert "NO_MARK" in codes(context={"mark": None})


# --- check 6: duplicate signal ---------------------------------------------


def test_a_signal_that_already_placed_an_order_blocks() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, duplicate_signal_order_id="FT-1124-0047"),
        "card_build",
    )
    assert "DUPLICATE_SIGNAL" in decision.codes
    assert "FT-1124-0047" in (
        next(r for r in decision.blocking if r.reason_code == "DUPLICATE_SIGNAL").message or ""
    )
    assert decision.approvable is False


# --- check 7: loss budgets and stop-outs (D2) ------------------------------


def test_todays_losses_plus_this_trade_over_the_daily_limit_blocks() -> None:
    # 5% of Rs 25,000 is Rs 1,250. Rs 900 lost plus Rs 500 at risk is Rs 1,400.
    assert "DAILY_LOSS_LIMIT" in codes(context={"realised_loss_today_paise": Paise(90_000)})
    # Rs 700 plus Rs 500 is Rs 1,200, one unit under.
    assert "DAILY_LOSS_LIMIT" not in codes(context={"realised_loss_today_paise": Paise(70_000)})


def test_unrealised_losses_count_towards_the_daily_limit() -> None:
    assert "DAILY_LOSS_LIMIT" in codes(context={"unrealised_loss_paise": Paise(90_000)})


def test_the_account_daily_loss_limit_blocks_everything() -> None:
    # 8% of a Rs 25,000 account is Rs 2,000.
    assert "ACCOUNT_DAILY_LOSS_LIMIT" in codes(context={"account_loss_today_paise": Paise(195_000)})
    assert "ACCOUNT_DAILY_LOSS_LIMIT" not in codes(
        context={"account_loss_today_paise": Paise(100_000)}
    )


def test_the_total_loss_limit_blocks() -> None:
    # 15% of Rs 25,000 is Rs 3,750.
    assert "TOTAL_LOSS_LIMIT" in codes(context={"total_loss_paise": Paise(330_000)})
    assert "TOTAL_LOSS_LIMIT" not in codes(context={"total_loss_paise": Paise(300_000)})


def test_two_stop_outs_today_block_every_new_entry() -> None:
    assert "TOO_MANY_STOPOUTS" in codes(context={"guard": GuardState(stopouts_today=2)})
    assert "TOO_MANY_STOPOUTS" not in codes(context={"guard": GuardState(stopouts_today=1)})


def test_a_loss_limit_block_can_never_be_approved() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, realised_loss_today_paise=Paise(90_000)),
        "card_build",
    )
    assert decision.approvable is False


# --- check 8: counts (approvable, D2) --------------------------------------


def test_three_open_positions_block_and_two_pass() -> None:
    assert "TOO_MANY_OPEN_POSITIONS" in codes(context={"open_positions": 3})
    assert "TOO_MANY_OPEN_POSITIONS" not in codes(context={"open_positions": 2})


def test_five_entries_today_block_and_four_pass() -> None:
    assert "TOO_MANY_TRADES_TODAY" in codes(context={"entries_today": 5})
    assert "TOO_MANY_TRADES_TODAY" not in codes(context={"entries_today": 4})


def test_a_count_block_is_approvable_as_a_one_off_confirm_card() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, open_positions=3), "card_build")
    assert decision.approvable is True
    counts = next(r for r in decision.blocking if r.check == 8)
    assert counts.check_class == "mandate"


# --- priority, completeness and purity -------------------------------------


def test_every_check_is_evaluated_even_after_the_first_failure() -> None:
    decision = check(
        draft_for(GOLD, leverage=D(6), stop=None),
        context_for(GOLD, open_positions=3, market_open=False, stopped=True),
        "card_build",
    )
    assert len(decision.blocking) >= 4
    assert {r.check for r in decision.results} >= {0, 1, 2, 3, 4, 5, 6, 7, 8}


def test_the_sentence_shown_is_the_highest_priority_one() -> None:
    # A loss limit outranks a count, which outranks nothing.
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, realised_loss_today_paise=Paise(90_000), open_positions=3),
        "card_build",
    )
    daily = next(r for r in decision.blocking if r.reason_code == "DAILY_LOSS_LIMIT")
    assert decision.message == daily.message


def test_stopped_outranks_every_other_sentence() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, stopped=True, realised_loss_today_paise=Paise(90_000)),
        "card_build",
    )
    assert "STOPPED" in (decision.codes)
    stopped = next(r for r in decision.blocking if r.reason_code == "STOPPED")
    assert decision.message == stopped.message


def test_a_mandate_block_beside_a_hard_block_is_not_approvable() -> None:
    decision = check(
        draft_for(GOLD),
        context_for(GOLD, open_positions=3, market_open=False),
        "card_build",
    )
    assert decision.approvable is False


def test_the_same_inputs_give_the_same_intent_digest() -> None:
    first = check(draft_for(GOLD), context_for(GOLD), "card_build")
    second = check(draft_for(GOLD), context_for(GOLD), "card_build")
    assert first.intent_digest == second.intent_digest


def test_a_different_size_gives_a_different_digest() -> None:
    first = check(draft_for(GOLD), context_for(GOLD), "card_build")
    second = check(draft_for(GOLD, size_contracts=4), context_for(GOLD), "card_build")
    assert first.intent_digest != second.intent_digest


def test_the_phase_is_carried_on_the_decision() -> None:
    assert check(draft_for(GOLD), context_for(GOLD), "pre_send").phase == "pre_send"


def test_no_message_ever_names_the_venue() -> None:
    # Rule 9: never name Delta in user-facing copy.
    for kwargs in (
        {"stopped": True},
        {"market_open": False},
        {"mark_age_seconds": 40},
        {"open_positions": 3},
        {"realised_loss_today_paise": Paise(90_000)},
        {"equity_paise": Paise(300_000)},
        {"guard": GuardState(last_stop_at=START)},
        {"duplicate_signal_order_id": "FT-1124-0001"},
    ):
        decision = check(draft_for(GOLD), context_for(GOLD, **kwargs), "card_build")
        for result in decision.results:
            assert "delta" not in (result.message or "").lower()


def test_every_result_serialises_for_the_risk_checks_row() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, stopped=True), "card_build")
    rows = decision.as_json()
    assert all(
        set(row) == {"check", "name", "passed", "reason_code", "class", "message", "values"}
        for row in rows
    )


def test_the_draft_user_must_match_nothing_else() -> None:
    # A sanity check that the factories agree, so a false pass is not hiding here.
    assert draft_for(GOLD).user_id == TEST_USER
