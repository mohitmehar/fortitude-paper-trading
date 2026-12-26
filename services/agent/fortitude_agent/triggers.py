"""The 15-minute re-check: code decides whether the model is worth calling (A3, decision 3).

``evaluate_triggers`` is pure. It looks at prices, positions and wallet
figures and returns the triggers that fired. ``may_call_model`` then applies the
limits: a stale price, the daily call cap, the per-instrument gap and the
unchanged-facts rule. A quiet day produces 96 checks and zero model calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import InstrumentSpec, Position, PriceTick, WalletFigure


@dataclass(frozen=True, slots=True)
class Trigger:
    kind: str  # large_move | position_stress | near_invalidation | wallet_signal
    instrument: str | None
    detail: str  # code-written, no market text


def evaluate_triggers(
    *,
    instruments: tuple[str, ...],
    prices: dict[str, PriceTick],
    price_15m_ago: dict[str, Decimal | None],
    specs: dict[str, InstrumentSpec],
    agent_positions: tuple[Position, ...],
    near_invalidation: dict[str, Decimal],
    wallet: tuple[WalletFigure, ...],
    cfg: AgentConfig,
) -> list[Trigger]:
    fired: list[Trigger] = []
    for sym in instruments:
        tick, before, spec = prices.get(sym), price_15m_ago.get(sym), specs.get(sym)
        if tick is None or before is None or spec is None or before == 0:
            continue
        move = abs(tick.price - before) / before
        if move > cfg.large_move_multiple * spec.typical_daily_move_pct:
            fired.append(Trigger("large_move", sym, "moved a lot in 15 minutes"))
    for pos in agent_positions:
        tick = prices.get(pos.instrument)
        if tick is None or pos.stop_distance == 0:
            continue
        lost = (
            (pos.entry_price - tick.price) if pos.side == "long" else (tick.price - pos.entry_price)
        )
        if lost >= cfg.stress_fraction * pos.stop_distance:
            fired.append(Trigger("position_stress", pos.instrument, "lost half its stop distance"))
    for sym, fraction_left in sorted(near_invalidation.items()):
        if fraction_left <= cfg.near_invalidation_fraction:
            fired.append(Trigger("near_invalidation", sym, "close to its 'wrong if' level"))
    for fig in wallet:
        if fig.threshold_crossed:
            fired.append(Trigger("wallet_signal", None, "a large-wallet figure crossed its line"))
    return fired


@dataclass(frozen=True, slots=True)
class CallGate:
    allowed: bool
    reason: str = ""  # stale_price | daily_cap | instrument_gap | same_facts | no_trigger


def may_call_model(
    *,
    triggers: list[Trigger],
    stale: bool,
    calls_today: int,
    last_call_at: dict[str, datetime | None],
    digest: bytes,
    last_digest: bytes | None,
    now: datetime,
    cfg: AgentConfig,
) -> CallGate:
    if not triggers:
        return CallGate(False, "no_trigger")
    if stale:
        return CallGate(False, "stale_price")
    if calls_today >= cfg.max_trigger_calls_per_day:
        return CallGate(False, "daily_cap")
    gap = timedelta(minutes=cfg.instrument_gap_minutes)
    symbols = [t.instrument for t in triggers if t.instrument]
    if symbols and all(
        (last := last_call_at.get(s)) is not None and now - last < gap for s in symbols
    ):
        return CallGate(False, "instrument_gap")
    if last_digest is not None and digest == last_digest:
        return CallGate(False, "same_facts")
    return CallGate(True)
