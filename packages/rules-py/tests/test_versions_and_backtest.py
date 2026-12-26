"""Versions with a diff, and backtest by case through Module 7's backtester and gate."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fortitude_rules.assemble import assemble
from fortitude_rules.backtest import can_run, run_version_backtest
from fortitude_rules.draft import Draft
from fortitude_rules.editing import confirm_all
from fortitude_rules.testing import model_case, model_reply
from fortitude_rules.versions import (
    ConfirmError,
    NoChange,
    StrategyVersion,
    confirm_draft,
    confirm_switch,
)
from fortitude_worker.lab.lifecycle import IllegalMove, Limits, RunVersion, apply_update
from fortitude_worker.lab.models import DailyBar
from fortitude_worker.lab.testing_data import (
    HAND_INSTRUMENT,
    T0,
    bar,
    flat,
    random_walk,
)

INSTRUMENT = replace(HAND_INSTRUMENT, contract_value=Decimal("0.01"))
NOW = T0 + timedelta(days=1200)
DIP = {"type": "price_change", "window_hours": 24, "op": "<=", "pct": "-2"}
WORDS = "Buy gold if it falls 2% in a day. Stop 2%, target 3%, risk Rs 500. "


def draft_of(*cases: dict, text: str = WORDS) -> Draft:
    result = assemble(model_reply(list(cases)), text)
    assert result.draft is not None
    return confirm_all(result.draft)


def dip_case(**kw: object) -> dict:
    base = {"stop": "2", "target": "3", "risk": 500, "entry": [DIP]}
    return model_case(**{**base, **kw})  # type: ignore[arg-type]


def v1() -> StrategyVersion:
    out = confirm_draft(draft_of(dip_case()), strategy_id="s1")
    assert isinstance(out, StrategyVersion)
    return out


# ---- versions ----------------------------------------------------------------


def test_version_one_has_no_diff_and_a_hash() -> None:
    v = v1()
    assert v.version == 1
    assert v.diff == ()
    assert len(v.spec_hash) == 64
    assert v.spec["version"] == 1


def test_an_edit_makes_version_two_with_a_rule_by_rule_diff() -> None:
    first = v1()
    edited = draft_of(
        dip_case(target="5"), text="Buy gold if it falls 2% in a day. Stop 2%, target 5%, risk 500"
    )
    second = confirm_draft(edited, strategy_id="s1", previous=first)
    assert isinstance(second, StrategyVersion)
    assert second.version == 2
    assert [row["text"] for row in second.diff] == [
        "Changed: A rule / target: Take profit 3% above entry -> Take profit 5% above entry"
    ]


def test_a_risk_change_is_in_the_diff_in_rupees() -> None:
    first = v1()
    edited = draft_of(dip_case(risk=300), text=WORDS.replace("500", "300"))
    second = confirm_draft(edited, strategy_id="s1", previous=first)
    assert isinstance(second, StrategyVersion)
    assert any("₹500 -> ₹300" in row["text"] for row in second.diff)


def test_an_identical_spec_makes_no_version() -> None:
    out = confirm_draft(draft_of(dip_case()), strategy_id="s1", previous=v1())
    assert isinstance(out, NoChange)
    assert out.message == "No change."


def test_a_deleted_case_is_named_in_the_diff() -> None:
    two = confirm_draft(
        draft_of(
            dip_case(label="Dip"),
            model_case(
                direction="short",
                entry=[{"type": "price_change", "window_hours": 24, "op": ">=", "pct": "2"}],
                label="Spike",
                stop="2",
                target="3",
                risk=500,
            ),
            text="Buy gold if it falls 2% in a day, short if it rises 2% in a day. "
            "Stop 2%, target 3%, risk 500.",
        ),
        strategy_id="s1",
    )
    assert isinstance(two, StrategyVersion)
    one = confirm_draft(draft_of(dip_case(label="Dip")), strategy_id="s1", previous=two)
    assert isinstance(one, StrategyVersion)
    assert any(row["kind"] == "removed" and "Spike" in str(row["where"]) for row in one.diff)


def test_a_draft_with_amber_left_cannot_be_confirmed() -> None:
    raw = assemble(model_reply([model_case(target="3")]), "buy gold if it falls 2% in a day")
    assert raw.draft is not None
    with pytest.raises(ConfirmError, match="amber"):
        confirm_draft(raw.draft, strategy_id="s1")


def test_a_draft_with_no_case_cannot_be_confirmed() -> None:
    with pytest.raises(ConfirmError):
        confirm_draft(Draft(), strategy_id="s1")


def test_a_running_strategy_never_changes_without_a_confirm() -> None:
    first = v1()
    edited = draft_of(dip_case(target="5"), text=WORDS.replace("3%", "5%"))
    second = confirm_draft(edited, strategy_id="s1", previous=first)
    assert isinstance(second, StrategyVersion)
    limits = Limits(2_500_000, 50_000, 300)
    run = RunVersion("run-1", "s1", running_version=1, limits=limits)
    # Making version 2 touches nothing about the run.
    assert run.running_version == 1
    assert run.pending is None
    # Even after he confirms, it applies only once the strategy is flat.
    pending = confirm_switch(run, second, "passed", limits, confirmed_at=NOW)
    assert pending.running_version == 1
    held, why = apply_update(pending, is_flat=False)
    assert held.running_version == 1
    assert why == "Waiting for your position to close"
    swapped, _ = apply_update(pending, is_flat=True)
    assert swapped.running_version == 2


def test_a_new_version_that_did_not_pass_leaves_the_old_one_running() -> None:
    second = replace(v1(), version=2)
    limits = Limits(2_500_000, 50_000, 300)
    run = RunVersion("run-1", "s1", running_version=1, limits=limits)
    with pytest.raises(IllegalMove, match="v1 is still running"):
        confirm_switch(run, second, "did_not_pass", limits, confirmed_at=NOW)


# ---- backtest by case ------------------------------------------------------------


def edge_bars(cycles: int = 110) -> list[DailyBar]:
    """A series with a built-in edge: every dip is followed by a rebound past 3%.

    Seven flat days at 100, then a dip bar (close 97.5), then a rebound bar that
    opens at 97.6 and trades up to 103. Hand-checkable, and the gate should pass.
    """
    bars: list[DailyBar] = []
    for c in range(cycles):
        base = c * 10
        bars += [flat(base + i, "100") for i in range(8)]
        bars.append(bar(base + 8, "100", "100", "97", "97.5"))
        bars.append(bar(base + 9, "97.6", "103", "97.6", "100"))
    return bars


def test_results_split_by_case_and_the_whole_strategy_first() -> None:
    one_pct_dip = {"type": "price_change", "window_hours": 24, "op": "<=", "pct": "-1"}
    reply = [
        dip_case(label="Dip", entry=[one_pct_dip]),
        model_case(
            direction="short",
            label="Spike",
            entry=[{"type": "price_change", "window_hours": 24, "op": ">=", "pct": "1"}],
            stop="2",
            target="3",
            risk=300,
        ),
    ]
    version = confirm_draft(
        draft_of(
            *reply,
            text="Buy gold if it falls 1% in a day, short if it rises 1% in a day. "
            "Stop 2%, target 3%, risk 500 and 300.",
        ),
        strategy_id="s1",
    )
    assert isinstance(version, StrategyVersion)
    report = run_version_backtest(version, random_walk(1095, 3), INSTRUMENT, now=NOW)
    assert [c.case_id for c in report.cases] == ["case_1", "case_2"]
    assert report.total.trades == sum(c.trades for c in report.cases)
    assert report.total.net_pnl_paise == sum(int(c.net_pnl_paise) for c in report.cases)
    # Different risk per case really sizes differently: both ran.
    assert all(c.trades > 0 for c in report.cases)
    assert report.source_tag == "exchange price history"


def test_a_rule_that_wins_every_time_passes_the_gate_and_may_run() -> None:
    report = run_version_backtest(v1(), edge_bars(), INSTRUMENT, now=NOW)
    assert report.gate_status == "passed", report.gate.reasons
    assert report.decision.allowed
    assert report.cases[0].trades >= 100
    assert report.cases[0].notes == ()


def test_a_rule_with_no_edge_does_not_pass_and_cannot_be_switched_on() -> None:
    report = run_version_backtest(v1(), random_walk(1095, 2), INSTRUMENT, now=NOW)
    assert report.gate_status == "did_not_pass"
    assert not report.decision.allowed
    assert report.decision.reason.startswith("Did not pass.")


def test_a_failed_or_missing_gate_never_allows_running() -> None:
    assert not can_run("not_run", None).allowed
    assert not can_run("stale", None).allowed
    assert not can_run("did_not_pass", None).allowed
    assert can_run("passed", None).allowed


def test_a_case_with_few_trades_says_so_and_a_silent_rule_says_it_never_triggered() -> None:
    bars = edge_bars(cycles=4)  # four dips: four trades
    report = run_version_backtest(v1(), bars, INSTRUMENT, now=NOW)
    assert report.cases[0].trades == 3 or report.cases[0].trades == 4
    assert report.cases[0].notes == ("Too few trades to judge.",)
    quiet = [flat(i, "100") for i in range(400)]
    silent = run_version_backtest(v1(), quiet, INSTRUMENT, now=NOW)
    assert silent.cases[0].notes == ("This rule never triggered in 1 year.",)
    assert silent.cases[0].trades == 0


def test_the_same_spec_and_data_give_the_same_result() -> None:
    bars = random_walk(900, 5)
    a = run_version_backtest(v1(), bars, INSTRUMENT, now=NOW)
    b = run_version_backtest(v1(), bars, INSTRUMENT, now=NOW)
    assert a.total == b.total
    assert a.cases == b.cases
    assert a.gate.tests == b.gate.tests
    assert a.data_hash == b.data_hash


def test_three_years_of_daily_data_finish_well_under_ten_seconds() -> None:
    started = time.perf_counter()
    run_version_backtest(v1(), random_walk(1095, 7), INSTRUMENT, now=NOW)
    assert time.perf_counter() - started < 10


def test_the_report_uses_the_labs_own_backtester_not_a_second_one() -> None:
    import fortitude_rules.backtest as module

    assert module.run_backtest.__module__ == "fortitude_worker.lab.backtest"
    assert module.run_gate.__module__ == "fortitude_worker.lab.gate"


def test_the_report_has_no_best_or_recommended_wording_and_no_venue() -> None:
    from fortitude_worker.lab.card import copy_violations

    report = run_version_backtest(v1(), random_walk(600, 4), INSTRUMENT, now=NOW)
    texts = [n for c in (report.total, *report.cases) for n in c.notes]
    texts += list(report.gate.reasons) + list(report.gate.robustness_lines)
    texts.append(report.decision.reason)
    assert copy_violations(texts) == []
    assert isinstance(report.data_from, datetime)
    assert report.data_from.tzinfo is UTC
