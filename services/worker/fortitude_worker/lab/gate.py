"""The robustness gate (L2).

A strategy version passes only if all of these hold, on its own backtest:

1. Positive after costs.
2. Still positive when fees, funding and slippage are doubled.
3. 30 or more trades.
4. Walk-forward: the window is cut into consecutive blocks, the frozen rules
   are counted in each, and enough blocks are positive.
5. Monte Carlo: the trade order is reshuffled 1,000 times (fixed seed). Few
   reshuffles may run into the loss limit, and the 95th-percentile deepest fall
   is capped.
6. Bootstrap: trades are resampled with replacement 1,000 times; few resamples
   may end in a loss.

Every threshold is an (Assumption) from the spec and lives in ``GateThresholds``
with a version, so a result records which thresholds judged it.

This is our own implementation of the three tests. It is not a port of anyone's
``validation.py``, so no third-party notice applies.

**What a reshuffle can and cannot show.** Reordering trades never changes their
sum, so "does a reshuffle end in a loss" would always repeat the backtest's own
sign. What a reshuffle does change is the path, so the Monte Carlo line counts
reshuffles whose path ran into the account's total-loss limit (15% of the
budget) on the way. The card says so in those words; it never claims a reshuffle
"lost money" when it means that. Bootstrap changes the sum, so its line is
literally "ended in a loss". Counts only: never a percentage, never a forecast.

All arithmetic is integer paise. The random draws use ``random.Random(seed)``
with ``randrange`` only, so the same seed gives the same result everywhere.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import gcd
from typing import Final, Literal

from fortitude_worker.lab.models import BacktestResult

GateOutcome = Literal["passed", "did_not_pass"]
GateStatus = Literal["not_run", "passed", "did_not_pass", "stale"]

DEFAULT_SEED: Final = 20_261_107


@dataclass(frozen=True, slots=True)
class GateThresholds:
    """Every number here is an (Assumption) from docs/specs/07, section L2."""

    version: str = "gate-1"
    min_trades: int = 30
    walk_forward_blocks: int = 6
    walk_forward_blocks_needed: int = 4
    monte_carlo_runs: int = 1_000
    #: "At most 1 in 5 end in a loss": numerator and denominator, no percentages.
    max_bad_share: tuple[int, int] = (1, 5)
    #: Total-loss limit as basis points of the budget (K1 default 15%).
    loss_limit_bps: int = 1_500
    #: 95th-percentile deepest fall may be at most this many bps of the budget.
    p95_fall_cap_bps: int = 3_000
    bootstrap_runs: int = 1_000
    stale_after_days: int = 35


@dataclass(frozen=True, slots=True)
class TestOutcome:
    __test__ = False  # pytest: this is not a test class

    name: str
    passed: bool
    detail: str
    #: The raw counts behind ``detail``, so the card can be rebuilt.
    counts: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class GateResult:
    outcome: GateOutcome
    tests: tuple[TestOutcome, ...]
    reasons: tuple[str, ...]
    robustness_lines: tuple[str, ...]
    seed: int
    thresholds: GateThresholds
    spec_hash: str
    data_hash: str
    engine_version: str
    computed_at: datetime

    @property
    def passed(self) -> bool:
        return self.outcome == "passed"


def ratio_phrase(count: int, total: int) -> str:
    """Counts, never a bare percentage: ``1 in 5`` or ``37 of 1,000``."""
    if count == 0:
        return f"0 of {total:,}"
    divisor = gcd(count, total)
    if count // divisor == 1:
        return f"1 in {total // divisor:,}"
    return f"{count:,} of {total:,}"


def _path_stats(pnls: Sequence[int]) -> tuple[int, int]:
    """``(deepest fall, lowest equity)`` of a P&L sequence, from a start of zero."""
    equity = 0
    peak = 0
    deepest = 0
    lowest = 0
    for value in pnls:
        equity += value
        peak = max(peak, equity)
        deepest = max(deepest, peak - equity)
        lowest = min(lowest, equity)
    return deepest, lowest


def _shuffled(values: Sequence[int], rng: random.Random) -> list[int]:
    out = list(values)
    for i in range(len(out) - 1, 0, -1):  # Fisher-Yates
        j = rng.randrange(i + 1)
        out[i], out[j] = out[j], out[i]
    return out


def walk_forward(base: BacktestResult, thresholds: GateThresholds) -> TestOutcome:
    """Count positive blocks. Trades are assigned to a block by the day they exit."""
    blocks = thresholds.walk_forward_blocks
    span = base.data_to - base.data_from
    totals = [0] * blocks
    for trade in base.trades:
        offset = (trade.exit_ts - base.data_from) / span if span else 0
        index = min(blocks - 1, max(0, int(offset * blocks)))
        totals[index] += int(trade.pnl_paise)
    positive = sum(1 for t in totals if t > 0)
    net = sum(totals)
    ok = net > 0 and positive >= thresholds.walk_forward_blocks_needed
    return TestOutcome(
        "walk_forward",
        ok,
        f"{positive} of {blocks} blocks positive after costs (needs "
        f"{thresholds.walk_forward_blocks_needed})",
        (("blocks_positive", positive), ("blocks", blocks), ("net_paise", net)),
    )


def monte_carlo(
    base: BacktestResult, thresholds: GateThresholds, seed: int
) -> tuple[TestOutcome, str]:
    pnls = [int(t.pnl_paise) for t in base.trades]
    budget = int(base.account.budget_paise)
    limit = budget * thresholds.loss_limit_bps // 10_000
    cap = budget * thresholds.p95_fall_cap_bps // 10_000
    rng = random.Random(seed)  # noqa: S311 - reproducible simulation, not security
    runs = thresholds.monte_carlo_runs
    bad = 0
    falls: list[int] = []
    for _ in range(runs):
        deepest, lowest = _path_stats(_shuffled(pnls, rng))
        falls.append(deepest)
        if -lowest >= limit or deepest >= limit:
            bad += 1
    falls.sort()
    p95 = falls[max(0, -(-95 * runs // 100) - 1)]
    num, den = thresholds.max_bad_share
    ok = bad * den <= runs * num and p95 <= cap
    line = (
        f"{ratio_phrase(bad, runs)} reshuffles of the trade order ran into the "
        f"{thresholds.loss_limit_bps // 100}% loss limit"
    )
    return (
        TestOutcome(
            "monte_carlo",
            ok,
            line,
            (("runs", runs), ("hit_loss_limit", bad), ("p95_fall_paise", p95), ("cap_paise", cap)),
        ),
        line,
    )


def bootstrap(
    base: BacktestResult, thresholds: GateThresholds, seed: int
) -> tuple[TestOutcome, str]:
    pnls = [int(t.pnl_paise) for t in base.trades]
    rng = random.Random(seed + 1)  # noqa: S311
    runs = thresholds.bootstrap_runs
    n = len(pnls)
    losses = 0
    if n:
        for _ in range(runs):
            if sum(pnls[rng.randrange(n)] for _ in range(n)) < 0:
                losses += 1
    else:
        losses = runs
    num, den = thresholds.max_bad_share
    ok = losses * den <= runs * num
    line = f"{ratio_phrase(losses, runs)} resamples of the trades ended in a loss"
    return (
        TestOutcome("bootstrap", ok, line, (("runs", runs), ("ended_in_loss", losses))),
        line,
    )


def run_gate(
    base: BacktestResult,
    stress: BacktestResult,
    *,
    spec_hash: str,
    now: datetime,
    thresholds: GateThresholds | None = None,
    seed: int = DEFAULT_SEED,
) -> GateResult:
    """Judge one backtest and its 2x-cost twin. Pure: no clock, no database."""
    thresholds = thresholds or GateThresholds()
    if stress.cost_profile.fee_multiplier <= base.cost_profile.fee_multiplier:
        raise ValueError("the stress backtest must be run at higher costs than the base one")
    if stress.data_hash != base.data_hash:
        raise ValueError("base and stress backtests must use the same data")

    count = base.metrics.trades
    net = int(base.metrics.net_pnl_paise)
    stressed = int(stress.metrics.net_pnl_paise)
    tests = [
        TestOutcome(
            "positive_after_costs",
            net > 0,
            "Positive after fees, funding and slippage"
            if net > 0
            else "Not positive after fees, funding and slippage",
            (("net_paise", net),),
        ),
        TestOutcome(
            "survives_2x_costs",
            stressed > 0,
            "Still positive with costs doubled"
            if stressed > 0
            else "Not positive once costs are doubled",
            (("net_paise", stressed),),
        ),
        TestOutcome(
            "minimum_trades",
            count >= thresholds.min_trades,
            f"Not enough trades ({count} of {thresholds.min_trades})"
            if count < thresholds.min_trades
            else f"{count} trades",
            (("trades", count), ("needed", thresholds.min_trades)),
        ),
        walk_forward(base, thresholds),
    ]
    mc, mc_line = monte_carlo(base, thresholds, seed)
    bs, bs_line = bootstrap(base, thresholds, seed)
    tests += [mc, bs]
    failed = [t for t in tests if not t.passed]
    return GateResult(
        outcome="passed" if not failed else "did_not_pass",
        tests=tuple(tests),
        reasons=tuple(f"Did not pass: {t.detail}" for t in failed),
        robustness_lines=(mc_line, bs_line),
        seed=seed,
        thresholds=thresholds,
        spec_hash=spec_hash,
        data_hash=base.data_hash,
        engine_version=base.engine_version,
        computed_at=now,
    )


def gate_status(
    result: GateResult | None,
    *,
    spec_hash: str,
    data_hash: str,
    engine_version: str,
    now: datetime,
) -> GateStatus:
    """What the version's ``gate_status`` column should say right now.

    A result is tied to the spec hash, the data and the engine version, and it
    expires after 35 days or on any change (spec L2, freshness).
    """
    if result is None:
        return "not_run"
    if (
        result.spec_hash != spec_hash
        or result.data_hash != data_hash
        or result.engine_version != engine_version
        or now - result.computed_at > timedelta(days=result.thresholds.stale_after_days)
    ):
        return "stale"
    return result.outcome
