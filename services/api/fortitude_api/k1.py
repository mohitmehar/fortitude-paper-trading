"""The K1 ceilings and the integer arithmetic around them.

Every column in ``risk_limits`` has a CHECK at these same numbers (migration
0010), so a limit can only be made tighter and the database agrees with this
file. Percentages are basis points and rupees are integer paise: no float.
(Assumption) values are the spec's defaults; the CHECKs are the real ceiling.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from fortitude_api.store_trader import RunLimits

PER_TRADE_BPS: Final = 200
DAILY_BPS: Final = 500
TOTAL_BPS: Final = 1500
ACCOUNT_DAILY_BPS: Final = 800
MAX_LEVERAGE: Final = Decimal(5)
MAX_OPEN: Final = 3
MAX_TRADES: Final = 5
COOLDOWN_MIN: Final = 30
MAX_STOPOUTS: Final = 2

STRATEGY_EXPIRY_DAYS: Final = 30
AGENT_EXPIRY_DAYS: Final = 14  # mandate days, spec 09
MIN_BUDGET_PAISE: Final = 100_000  # Assumption: Rs 1,000
DEFAULT_BUDGET_PAISE: Final = 1_000_000  # spec 07: Rs 10,000

UNLOCK_TRADES: Final = 5
UNLOCK_DAYS: Final = 7

__all__ = ["Figures", "figures", "loss_paise"]


def loss_paise(budget_paise: int, bps: int) -> int:
    """The rupees a basis-point limit allows. "Most you can lose" rounds up."""
    return -(-budget_paise * bps // 10_000)


def _floor_bps(amount_paise: int, budget_paise: int) -> int:
    """A typed rupee amount as bps of the budget, rounded down so it never loosens."""
    return amount_paise * 10_000 // budget_paise


@dataclass(frozen=True, slots=True)
class Figures:
    """What a budget and two typed limits come to, or why they cannot."""

    budget_paise: int
    per_trade_paise: int
    per_trade_cap_paise: int
    daily_loss_paise: int
    daily_loss_cap_paise: int
    total_loss_paise: int
    worst_day_paise: int
    limits: RunLimits
    problem: str | None  # a key: budget_low | per_trade_high | daily_high | None


def figures(budget_paise: int, per_trade_paise: int | None, daily_paise: int | None) -> Figures:
    cap_trade = budget_paise * PER_TRADE_BPS // 10_000
    cap_day = budget_paise * DAILY_BPS // 10_000
    per_trade = cap_trade if per_trade_paise is None else per_trade_paise
    daily = cap_day if daily_paise is None else daily_paise
    problem: str | None = None
    if budget_paise < MIN_BUDGET_PAISE:
        problem = "budget_low"
    elif per_trade <= 0 or per_trade > cap_trade:
        problem = "per_trade_high"
    elif daily <= 0 or daily > cap_day:
        problem = "daily_high"
    safe_budget = max(budget_paise, 1)
    trade_bps = max(1, min(PER_TRADE_BPS, _floor_bps(max(per_trade, 0), safe_budget)))
    daily_bps = max(trade_bps, min(DAILY_BPS, _floor_bps(max(daily, 0), safe_budget)))
    limits = RunLimits(
        budget_paise=budget_paise,
        per_trade_loss_bps=trade_bps,
        daily_loss_bps=daily_bps,
        total_loss_bps=TOTAL_BPS,
        max_leverage=MAX_LEVERAGE,
        max_open_positions=MAX_OPEN,
        max_trades_per_day=MAX_TRADES,
    )
    return Figures(
        budget_paise=budget_paise,
        per_trade_paise=per_trade,
        per_trade_cap_paise=cap_trade,
        daily_loss_paise=daily,
        daily_loss_cap_paise=cap_day,
        total_loss_paise=budget_paise * TOTAL_BPS // 10_000,
        worst_day_paise=loss_paise(budget_paise, daily_bps),
        limits=limits,
        problem=problem,
    )
