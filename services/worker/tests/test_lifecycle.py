"""Listing status, D5 paper timing, switch-on and version updates (M1, M3, M6)."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import timedelta

import pytest

from fortitude_worker.lab.card import MarketEntry, marketplace_order
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.lab.lifecycle import (
    IllegalMove,
    Limits,
    ListingChecks,
    RunVersion,
    Status,
    apply_update,
    can_switch_on,
    confirm_update,
    diff_specs,
    effective_version,
    entries_allowed,
    move_status,
    paper_progress,
    update_notice,
)
from fortitude_worker.lab.testing_data import T0

ALL4 = ListingChecks(True, True, True, True)
ALL5 = ListingChecks(True, True, True, True, paper_stage_complete=True)


def mv(current: Status, target: Status, **kw):  # type: ignore[no-untyped-def]
    args = dict(
        slug="gold",
        version=1,
        current=current,
        target=target,
        reason="because",
        actor="owner",
        at=T0,
        checks=ALL5,
        gate_status="passed",
    )
    args.update(kw)
    return move_status(**args)


def test_paper_label_is_day_n_of_14_and_the_card_says_the_check_is_unfinished() -> None:
    p = paper_progress(T0, T0 + timedelta(days=4), signals_fired=0, signals_match=True)
    assert p.label == "Paper, day 5 of 14"
    assert p.card_note == "The 14-day forward check is not finished."
    assert not p.eligible_for_listing


def test_traders_can_switch_on_a_paper_strategy_that_passed_the_gate() -> None:
    p = paper_progress(T0, T0 + timedelta(days=2), signals_fired=0, signals_match=True)
    decision = can_switch_on(Status.PAPER, "passed", paper=p)
    assert decision.allowed and not decision.forward_check_finished


def test_listed_after_14_days_with_matching_signals() -> None:
    p = paper_progress(T0, T0 + timedelta(days=14), signals_fired=2, signals_match=True)
    assert p.eligible_for_listing
    change = mv(Status.PAPER, Status.LISTED, paper=p)
    assert change.to_status is Status.LISTED


def test_a_signal_mismatch_blocks_listing() -> None:
    p = paper_progress(T0, T0 + timedelta(days=20), signals_fired=2, signals_match=False)
    with pytest.raises(IllegalMove):
        mv(Status.PAPER, Status.LISTED, paper=p)


def test_no_signal_in_14_days_extends_to_30_then_waits_for_the_owner() -> None:
    p = paper_progress(T0, T0 + timedelta(days=15), signals_fired=0, signals_match=True)
    assert p.of_days == 30 and not p.eligible_for_listing and not p.needs_owner_decision
    assert "up to 30 days" in p.card_note
    late = paper_progress(T0, T0 + timedelta(days=31), signals_fired=0, signals_match=True)
    assert late.needs_owner_decision and not late.eligible_for_listing


def test_candidate_cannot_reach_listed_and_every_move_needs_a_reason() -> None:
    with pytest.raises(IllegalMove, match="cannot move"):
        mv(Status.CANDIDATE, Status.LISTED)
    with pytest.raises(IllegalMove, match="reason"):
        mv(Status.CANDIDATE, Status.PAPER, reason="  ")


def test_missing_any_one_of_the_checks_blocks_the_move() -> None:
    p = paper_progress(T0, T0 + timedelta(days=20), signals_fired=2, signals_match=True)
    for field in ("positive_after_costs", "survives_2x_costs", "minimum_trades", "walk_forward"):
        broken = replace(ALL5, **{field: False})
        with pytest.raises(IllegalMove):
            mv(Status.PAPER, Status.LISTED, checks=broken, paper=p)
    with pytest.raises(IllegalMove):
        mv(Status.CANDIDATE, Status.PAPER, checks=ListingChecks(True, True, False, True))
    with pytest.raises(IllegalMove):
        mv(Status.CANDIDATE, Status.PAPER, gate_status="stale")


def test_watch_returns_to_listed_only_after_two_clean_weeks_and_retired_is_final() -> None:
    with pytest.raises(IllegalMove):
        mv(Status.WATCH, Status.LISTED, clean_recheck_weeks=1)
    assert mv(Status.WATCH, Status.LISTED, clean_recheck_weeks=2).to_status is Status.LISTED
    assert mv(Status.LISTED, Status.RETIRED).to_status is Status.RETIRED
    with pytest.raises(IllegalMove):
        mv(Status.RETIRED, Status.LISTED)


def test_switch_on_blocks() -> None:
    assert not can_switch_on(Status.WATCH, "passed").allowed
    assert not can_switch_on(Status.CANDIDATE, "passed").allowed
    assert can_switch_on(Status.LISTED, "did_not_pass").reason == (
        "This strategy did not pass the safety check."
    )
    assert can_switch_on(Status.LISTED, "stale").reason == "The safety check is out of date."
    assert not can_switch_on(Status.LISTED, "passed", instrument_has_other_owner=True).allowed


def test_stale_gate_pauses_entries_and_retire_notice_has_a_grace_week() -> None:
    now = T0 + timedelta(days=10)
    assert not entries_allowed(Status.LISTED, "stale", now=now)
    assert entries_allowed(
        Status.RETIRED, "passed", retire_notice_sent_at=T0 + timedelta(days=5), now=now
    )
    assert not entries_allowed(Status.RETIRED, "passed", retire_notice_sent_at=T0, now=now)
    assert not entries_allowed(
        Status.RETIRED,
        "passed",
        retire_notice_sent_at=T0 + timedelta(days=9),
        retire_notice_seen_at=T0 + timedelta(days=9),
        now=now,
    )


OLD = Limits(1_000_000, 20_000, 500)


def test_an_update_never_changes_a_running_strategy_until_he_confirms() -> None:
    run = RunVersion("r1", "gold", 1, OLD)
    assert update_notice(run, 2) == "Version 2 is available. What changed: see the rule changes."
    # Publishing version 2 and even trying to apply does nothing without a confirmation.
    same, _ = apply_update(run, is_flat=True)
    assert effective_version(same) == 1


def test_a_confirmed_update_waits_until_flat() -> None:
    run = confirm_update(RunVersion("r1", "gold", 1, OLD), 2, OLD, confirmed_at=T0)
    waiting, message = apply_update(run, is_flat=False)
    assert effective_version(waiting) == 1
    assert message == "Waiting for your position to close"
    applied, _ = apply_update(run, is_flat=True)
    assert effective_version(applied) == 2 and applied.pending is None


def test_an_update_cannot_loosen_limits() -> None:
    with pytest.raises(IllegalMove, match="never loosen"):
        confirm_update(
            RunVersion("r1", "gold", 1, OLD), 2, Limits(1_000_000, 30_000, 500), confirmed_at=T0
        )
    tighter = Limits(900_000, 10_000, 400)
    assert confirm_update(RunVersion("r1", "gold", 1, OLD), 2, tighter, confirmed_at=T0).pending


def test_rule_level_diff_names_added_removed_and_changed() -> None:
    old = load_launch_strategies()["dip-nasdaq-100"]
    new = copy.deepcopy(dict(old))
    case = new["cases"][0]
    case["stop"]["pct_from_entry"] = "1.5"
    del case["time_exit"]
    case["signal_exit"] = {"all_of": [{"type": "rsi", "period": 2, "op": ">", "level": 70}]}
    kinds = {(c.kind, c.where.split(" / ")[1]) for c in diff_specs(old, new)}
    assert kinds == {("changed", "stop"), ("removed", "time exit"), ("added", "signal exit")}
    changed = next(c for c in diff_specs(old, new) if c.kind == "changed")
    assert changed.text == (
        "Changed: Long after a 2% one-day fall in an uptrend / stop: "
        "Stop 2% below entry -> Stop 1.5% below entry"
    )


def test_the_sort_puts_a_high_return_low_robustness_fixture_below() -> None:
    lucky = MarketEntry("A lucky one", 1000, 400, 100_000, net_pnl_paise=9_000_000)
    steady = MarketEntry("Steady", 1000, 50, 200_000, net_pnl_paise=100_000)
    same_rob_small_fall = MarketEntry("Beta", 1000, 50, 150_000)
    order = marketplace_order([lucky, steady, same_rob_small_fall])
    assert [e.name for e in order] == ["Beta", "Steady", "A lucky one"]


# --- The owner's beta switch (ADR 0011) -------------------------------------------


def test_without_the_beta_flag_nothing_reaches_listed_without_a_pass() -> None:
    """Off means unchanged: the default is exactly the old rule."""
    for gate in ("did_not_pass", "not_run"):
        with pytest.raises(IllegalMove):
            mv(Status.CANDIDATE, Status.LISTED, gate_status=gate)
        with pytest.raises(IllegalMove):
            mv(Status.PAPER, Status.LISTED, gate_status=gate)
    assert not mv(Status.CANDIDATE, Status.PAPER).beta_unchecked
    assert not can_switch_on(Status.LISTED, "did_not_pass").allowed


def test_the_beta_flag_lists_on_the_backtest_alone_and_says_so() -> None:
    nothing = ListingChecks(False, False, False, False)
    for current in (Status.CANDIDATE, Status.PAPER):
        change = mv(
            current, Status.LISTED, gate_status="did_not_pass", checks=nothing, beta_unchecked=True
        )
        assert change.to_status is Status.LISTED and change.beta_unchecked
    # It lists, and nothing else: no other move is opened by the flag.
    for current, target in ((Status.WATCH, Status.LISTED), (Status.CANDIDATE, Status.PAPER)):
        with pytest.raises(IllegalMove, match="beta switch"):
            mv(current, target, beta_unchecked=True)


def test_a_beta_listing_may_be_switched_on_but_not_when_stale_or_taken() -> None:
    d = can_switch_on(Status.LISTED, "did_not_pass", beta_unchecked=True)
    assert d.allowed and not d.forward_check_finished  # it skipped the paper run
    assert not can_switch_on(Status.LISTED, "stale", beta_unchecked=True).allowed
    assert not can_switch_on(
        Status.LISTED, "did_not_pass", beta_unchecked=True, instrument_has_other_owner=True
    ).allowed
    # The flag only speaks for a listing: a Candidate or Watch row is unchanged by it.
    assert not can_switch_on(Status.CANDIDATE, "did_not_pass", beta_unchecked=True).allowed
    assert not can_switch_on(Status.WATCH, "did_not_pass", beta_unchecked=True).allowed
