"""What an event could do to his positions, in rupees, from our own price history.

All code, no model. For each instrument the last N similar events give signed
moves over a fixed window afterwards. From them: the typical (median) and the
largest move on each side. Applied to a position's notional, that is the rupee
effect shown beside each outcome. Fewer than the minimum events: "Too few past
events", and no figure.

Rounding follows the repo's rule: a loss is rounded up to the paise (it is never
shown smaller than it is) and a gain down.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_FLOOR, Decimal
from statistics import median

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import EventTrade, PastMove, Position


@dataclass(frozen=True, slots=True)
class MoveStats:
    n: int
    enough: bool
    typical_rise: Decimal | None
    worst_rise: Decimal | None
    typical_fall: Decimal | None
    worst_fall: Decimal | None


def summarise_moves(moves: list[PastMove], cfg: AgentConfig) -> MoveStats:
    recent = sorted(moves, key=lambda m: m.event_ts)[-cfg.similar_events :]
    n = len(recent)
    rises = [m.move for m in recent if m.move > 0]
    falls = [-m.move for m in recent if m.move < 0]
    return MoveStats(
        n=n,
        enough=n >= cfg.similar_events_min,
        typical_rise=median(rises) if rises else None,
        worst_rise=max(rises) if rises else None,
        typical_fall=median(falls) if falls else None,
        worst_fall=max(falls) if falls else None,
    )


def pnl_paise(notional_paise: int, move: Decimal, side: str) -> int:
    """Signed profit in paise for a price ``move`` (a signed fraction) on a position."""
    raw = Decimal(notional_paise) * move * (1 if side == "long" else -1)
    # Floor does both jobs: a gain 1.8 -> 1 (down), a loss -1.2 -> -2 (magnitude up).
    return int(raw.to_integral_value(rounding=ROUND_FLOOR))


@dataclass(frozen=True, slots=True)
class ScenarioImpact:
    scenario: str  # "rise" | "fall"
    typical_paise: int | None
    worst_paise: int | None


def position_impacts(position: Position, stats: MoveStats) -> list[ScenarioImpact]:
    if not stats.enough:
        return []
    out: list[ScenarioImpact] = []
    for scenario, typical, worst, sign in (
        ("rise", stats.typical_rise, stats.worst_rise, Decimal(1)),
        ("fall", stats.typical_fall, stats.worst_fall, Decimal(-1)),
    ):
        out.append(
            ScenarioImpact(
                scenario=scenario,
                typical_paise=(
                    None
                    if typical is None
                    else pnl_paise(position.notional_paise, sign * typical, position.side)
                ),
                worst_paise=(
                    None
                    if worst is None
                    else pnl_paise(position.notional_paise, sign * worst, position.side)
                ),
            )
        )
    return out


@dataclass(frozen=True, slots=True)
class OwnHistory:
    n: int
    enough: bool
    wins: int
    total_paise: int


def own_history(trades: list[EventTrade], cfg: AgentConfig) -> OwnHistory:
    """His own fills within 30 minutes of past events of this type."""
    window = timedelta(minutes=cfg.own_trade_window_minutes)
    near = [t for t in trades if abs(t.fill_ts - t.event_ts) <= window]
    return OwnHistory(
        n=len(near),
        enough=len(near) >= cfg.own_trades_min,
        wins=sum(1 for t in near if t.pnl_paise > 0),
        total_paise=sum(t.pnl_paise for t in near),
    )
