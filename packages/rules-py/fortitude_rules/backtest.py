"""Backtest by case, robustness gate, and may-it-run (L1, L2, S21).

There is no second backtester. This module calls Module 7's
``fortitude_worker.lab.backtest.run_backtest`` and
``fortitude_worker.lab.gate.run_gate`` and arranges their output the way S21
shows it: the whole strategy first, then one block per case.

Size is per case but ``rules_spec.v1`` has no size field, so the lab sizes every
trade from one account. For each distinct risk among the cases this runs the
whole strategy once at that risk and keeps each case's trades from the run at its
own risk. Signals do not depend on size (a skipped, too-small entry aside), so
overlaps match across runs. (Assumption; a per-case size in the schema removes
the need. See docs/schema-requests/module-8.md.)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Final

from fortitude_core.market_hours import MarketHolidays
from fortitude_core.money import Paise
from fortitude_rules.versions import StrategyVersion
from fortitude_rules.vocabulary import RulesLimits
from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.gate import GateResult, GateStatus, gate_status, run_gate
from fortitude_worker.lab.lifecycle import SwitchDecision
from fortitude_worker.lab.metrics import rebuild
from fortitude_worker.lab.models import (
    BacktestResult,
    CostProfile,
    DailyBar,
    FundingPoint,
    InstrumentSpec,
    RefAccount,
    Trade,
)

__all__ = ["BacktestReport", "CaseBlock", "can_run", "run_version_backtest"]

_SECONDS_PER_DAY: Final = 86_400


@dataclass(frozen=True, slots=True)
class CaseBlock:
    case_id: str
    label: str
    trades: int
    wins: int
    net_pnl_paise: Paise
    worst_month_paise: Paise
    worst_month: str
    deepest_fall_paise: Paise
    fees_paise: Paise
    avg_hold_days: Decimal
    #: Plain-words notes: "Too few trades to judge", "never triggered in N years".
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BacktestReport:
    strategy_id: str
    version: int
    total: CaseBlock
    cases: tuple[CaseBlock, ...]
    skipped_signals: int
    gate: GateResult
    gate_status: GateStatus
    decision: SwitchDecision
    warnings: tuple[str, ...]
    data_from: datetime
    data_to: datetime
    data_hash: str
    engine_version: str
    source_tag: str


def _block(
    case_id: str, label: str, trades: Sequence[Trade], years: int, min_trades: int
) -> CaseBlock:
    m = rebuild(trades)
    held = sum(
        (t.exit_ts - t.entry_ts).days * _SECONDS_PER_DAY + (t.exit_ts - t.entry_ts).seconds
        for t in trades
    )
    avg = Decimal(0)
    if trades:
        exact = Decimal(held) / (len(trades) * _SECONDS_PER_DAY)
        # Tenths of a day, or hundredths when the holds are hours (an intraday rule).
        avg = exact.quantize(Decimal("0.1") if exact >= 1 else Decimal("0.01"))
    notes: list[str] = []
    if not trades:
        notes.append(f"This rule never triggered in {years} year{'s' if years != 1 else ''}.")
    elif len(trades) < min_trades:
        notes.append("Too few trades to judge.")
    return CaseBlock(
        case_id=case_id,
        label=label,
        trades=m.trades,
        wins=m.wins,
        net_pnl_paise=m.net_pnl_paise,
        worst_month_paise=m.worst_month_paise,
        worst_month=m.worst_month,
        deepest_fall_paise=m.deepest_fall_paise,
        fees_paise=m.fees_paise,
        avg_hold_days=avg,
        notes=tuple(notes),
    )


def _run_by_size(
    version: StrategyVersion,
    bars: Sequence[DailyBar],
    instrument: InstrumentSpec,
    funding: Sequence[FundingPoint],
    budget_paise: int,
    costs: CostProfile,
    holidays: MarketHolidays | None = None,
) -> BacktestResult:
    """One result whose trades are each case's trades at that case's own risk."""
    sizes = sorted(set(version.risk_paise.values()))
    runs: dict[int, BacktestResult] = {}
    for size in sizes:
        account = RefAccount(budget_paise=budget_paise, risk_per_trade_paise=size)
        runs[size] = run_backtest(
            version.spec,
            bars,
            instrument,
            funding=funding,
            account=account,
            costs=costs,
            holidays=holidays,
        )
    first = runs[sizes[0]]
    trades: list[Trade] = []
    for case_id, size in version.risk_paise.items():
        trades += [t for t in runs[size].trades if t.case_id == case_id]
    trades.sort(key=lambda t: (t.entry_ts, t.case_id))
    return replace(first, trades=tuple(trades), metrics=rebuild(trades))


def can_run(status: GateStatus, gate: GateResult | None) -> SwitchDecision:
    """A failing or stale strategy can be edited but never switched on (PRD test 9)."""
    if status == "passed":
        return SwitchDecision(True, "")
    if status == "stale":
        return SwitchDecision(False, "The safety check is out of date. Run it again.")
    if status == "not_run":
        return SwitchDecision(False, "Run the backtest and safety check first.")
    why = gate.reasons[0] if gate and gate.reasons else "The safety check did not pass."
    return SwitchDecision(False, f"Did not pass. {why}")


def run_version_backtest(
    version: StrategyVersion,
    bars: Sequence[DailyBar],
    instrument: InstrumentSpec,
    *,
    now: datetime,
    funding: Sequence[FundingPoint] = (),
    budget_paise: int = 2_500_000,
    costs: CostProfile | None = None,
    limits: RulesLimits | None = None,
    source_tag: str = "exchange price history",
    holidays: MarketHolidays | None = None,
) -> BacktestReport:
    """Backtest every case, then judge the whole strategy with Module 7's gate."""
    limits = limits or RulesLimits()
    costs = costs or CostProfile()
    base = _run_by_size(version, bars, instrument, funding, budget_paise, costs, holidays)
    stress = _run_by_size(
        version, bars, instrument, funding, budget_paise, costs.stressed(), holidays
    )
    years = max(1, (base.data_to - base.data_from).days // 365)

    labels = {c["id"]: c["label"] for c in version.spec["cases"]}
    blocks = tuple(
        _block(
            cid,
            labels[cid],
            [t for t in base.trades if t.case_id == cid],
            years,
            limits.min_case_trades,
        )
        for cid in version.risk_paise
    )
    total = _block("total", str(version.spec["name"]), base.trades, years, limits.min_case_trades)

    gate = run_gate(base, stress, spec_hash=version.spec_hash, now=now)
    status = gate_status(
        gate,
        spec_hash=version.spec_hash,
        data_hash=base.data_hash,
        engine_version=base.engine_version,
        now=now,
    )
    return BacktestReport(
        strategy_id=version.strategy_id,
        version=version.version,
        total=total,
        cases=blocks,
        skipped_signals=base.skipped_signals,
        gate=gate,
        gate_status=status,
        decision=can_run(status, gate),
        warnings=base.warnings,
        data_from=base.data_from,
        data_to=base.data_to,
        data_hash=base.data_hash,
        engine_version=base.engine_version,
        source_tag=source_tag,
    )
