"""The scorecard against simply holding (A6, admin S34).

The PRD is blunt that most models lost money in a two-week tournament, so this
page exists to make that visible, not to flatter the agent. For each agent and
overall: proposals, taken, rupee result, hit rate, deepest fall, and the result
of simply holding the same instrument over the same window at the same
notional. Proposals he skipped are shown apart as "if taken" and labelled
hypothetical. Under 30 trades the page says it cannot tell skill from luck.

Pure functions over rows the caller supplies (one query over ``trade_cards``,
fills and prices; this module does not touch a database).

Assumption: the Module 7 bootstrap is not available yet, so a small seeded
bootstrap on the trade results stands in for it above the minimum.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

from fortitude_agent.config import AgentConfig


@dataclass(frozen=True, slots=True)
class ScoreRow:
    card_id: str
    instrument: str
    kind: str  # trade | hedge
    taken: bool
    closed_order: int  # position in time, for the drawdown
    pnl_paise: int  # real if taken; "if taken" (hypothetical) otherwise
    hold_pnl_paise: int  # long the same instrument, same notional, same window
    unhedged_pnl_paise: int | None = None  # hedges only: the position without the hedge


def hold_pnl(notional_paise: int, entry: Decimal, exit_: Decimal) -> int:
    """Long, same notional, same window. Floor: a loss rounds away from zero."""
    raw = Decimal(notional_paise) * (exit_ - entry) / entry
    return int(raw.to_integral_value(rounding=ROUND_FLOOR))


@dataclass(frozen=True, slots=True)
class Scorecard:
    proposals: int
    taken: int
    result_paise: int
    hit_rate_pct: int | None
    deepest_fall_paise: int
    hold_paise: int
    vs_hold_paise: int
    beat_hold: bool
    if_taken_paise: int  # hypothetical, shown separately
    hedge_unhedged_paise: int | None
    luck_line: str


def _deepest_fall(pnls: list[int]) -> int:
    peak = running = worst = 0
    for p in pnls:
        running += p
        peak = max(peak, running)
        worst = min(worst, running - peak)
    return -worst


def _luck(pnls: list[int], cfg: AgentConfig) -> str:
    n = len(pnls)
    if n < cfg.scorecard_min_trades:
        return f"Under {cfg.scorecard_min_trades} trades: too few to tell skill from luck."
    rng = random.Random(20261107)  # noqa: S311 (a seeded resample, not security)
    wins = sum(1 for _ in range(2000) if sum(rng.choices(pnls, k=n)) > 0)
    if wins >= 1900:
        return "Results are positive in 95% of resamples. That is a signal, not proof."
    return "Results cannot be told apart from luck yet."


def compute(rows: list[ScoreRow], cfg: AgentConfig) -> Scorecard:
    taken = sorted((r for r in rows if r.taken), key=lambda r: r.closed_order)
    skipped = [r for r in rows if not r.taken]
    pnls = [r.pnl_paise for r in taken]
    result = sum(pnls)
    hold = sum(r.hold_pnl_paise for r in taken)
    hedges = [r for r in taken if r.kind == "hedge" and r.unhedged_pnl_paise is not None]
    return Scorecard(
        proposals=len(rows),
        taken=len(taken),
        result_paise=result,
        hit_rate_pct=(sum(1 for p in pnls if p > 0) * 100 // len(pnls)) if pnls else None,
        deepest_fall_paise=_deepest_fall(pnls),
        hold_paise=hold,
        vs_hold_paise=result - hold,
        beat_hold=result > hold,
        if_taken_paise=sum(r.pnl_paise for r in skipped),
        hedge_unhedged_paise=(sum(r.unhedged_pnl_paise or 0 for r in hedges) if hedges else None),
        luck_line=_luck(pnls, cfg),
    )
