"""Robustness gate acceptance tests (spec L2): robust fixture passes, weak ones fail."""

from __future__ import annotations

from datetime import timedelta

import pytest

from fortitude_worker.lab.gate import (
    GateThresholds,
    gate_status,
    ratio_phrase,
    run_gate,
)
from fortitude_worker.lab.testing_data import T0, synthetic_result

NOW = T0 + timedelta(days=1200)


def judge(pnls: list[int], stress: list[int] | None = None):  # type: ignore[no-untyped-def]
    base = synthetic_result(pnls)
    twin = synthetic_result(stress if stress is not None else pnls, fee_multiplier="2")
    return run_gate(base, twin, spec_hash="s" * 8, now=NOW)


# 36 trades, steady: +Rs 100 four times in five, -Rs 100 one in five, so every
# six-month block is positive and the trade order hardly matters.
ROBUST = ([10_000] * 4 + [-10_000]) * 7 + [10_000]


def test_a_robust_fixture_passes_all_the_tests() -> None:
    result = judge(ROBUST)
    assert result.passed, result.reasons
    assert {t.name for t in result.tests} == {
        "positive_after_costs",
        "survives_2x_costs",
        "minimum_trades",
        "walk_forward",
        "monte_carlo",
        "bootstrap",
    }
    assert result.reasons == ()
    # Counts, never a bare percentage and never a forecast.
    for line in result.robustness_lines:
        assert "%" not in line.replace("% loss limit", "")
        assert "will" not in line.lower()


def test_a_clearly_negative_out_of_sample_block_fails_walk_forward() -> None:
    # The early blocks make money, the last three lose it: only 3 of 6 positive.
    first = [10_000] * 21  # the first three blocks
    last = [-5_000] * 21  # the last three lose, though the total stays positive
    result = judge(first + last)
    wf = next(t for t in result.tests if t.name == "walk_forward")
    assert not wf.passed
    assert result.outcome == "did_not_pass"
    assert any("blocks positive" in r for r in result.reasons)


def test_too_few_trades_names_the_count() -> None:
    result = judge([10_000] * 18)
    assert not result.passed
    assert "Did not pass: Not enough trades (18 of 30)" in result.reasons


def test_negative_after_costs_fails() -> None:
    result = judge([-10_000] * 40)
    assert not result.passed
    assert any("Not positive after" in r for r in result.reasons)


def test_a_strategy_that_dies_at_double_costs_fails() -> None:
    result = judge(ROBUST, stress=[-100] * 36)
    names = {t.name for t in result.tests if not t.passed}
    assert names == {"survives_2x_costs"}


def test_bootstrap_catches_a_lucky_few() -> None:
    # Net positive only because of one big winner among many small losers.
    pnls = [-1_000] * 34 + [40_000, 30_000]
    result = judge(pnls)
    boot = next(t for t in result.tests if t.name == "bootstrap")
    assert not boot.passed


def test_monte_carlo_counts_reshuffles_that_hit_the_loss_limit() -> None:
    # Budget Rs 25,000, limit 15% = Rs 3,750 = 375,000 paise. A run of big losers
    # can reach it depending on order.
    pnls = [-100_000] * 6 + [100_000] * 24 + [50_000] * 6
    result = judge(pnls)
    mc = next(t for t in result.tests if t.name == "monte_carlo")
    counts = dict(mc.counts)
    assert counts["runs"] == 1_000
    assert 0 <= counts["hit_loss_limit"] <= 1_000
    assert "reshuffles of the trade order" in mc.detail


def test_same_seed_same_numbers() -> None:
    assert judge(ROBUST).tests == judge(ROBUST).tests


def test_ratio_phrase_is_counts() -> None:
    assert ratio_phrase(200, 1000) == "1 in 5"
    assert ratio_phrase(0, 1000) == "0 of 1,000"
    assert ratio_phrase(37, 1000) == "37 of 1,000"


def test_gate_status_expires_after_35_days_and_on_any_change() -> None:
    result = judge(ROBUST)
    args = dict(spec_hash="s" * 8, data_hash=result.data_hash, engine_version=result.engine_version)
    assert gate_status(None, now=NOW, **args) == "not_run"
    assert gate_status(result, now=NOW + timedelta(days=34), **args) == "passed"
    assert gate_status(result, now=NOW + timedelta(days=36), **args) == "stale"
    assert gate_status(result, now=NOW, **{**args, "spec_hash": "other"}) == "stale"
    assert gate_status(result, now=NOW, **{**args, "data_hash": "other"}) == "stale"


def test_gate_refuses_a_stress_run_that_is_not_stressed() -> None:
    base = synthetic_result(ROBUST)
    with pytest.raises(ValueError, match="higher costs"):
        run_gate(base, synthetic_result(ROBUST), spec_hash="s", now=NOW)


def test_thresholds_are_a_versioned_config() -> None:
    assert GateThresholds().version == "gate-1"
    assert GateThresholds().min_trades == 30
