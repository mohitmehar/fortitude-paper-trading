"""Confirm-each until automatic is earned (A4, K4).

A new agent starts confirm-each. Automatic unlocks after 5 confirmed trades or
7 days of confirm-each with no breach, and only if he asked for it at signing.
A breach (a hard-limit block, a daily-loss hit, a missed stop) puts it back.
``STOP`` is a flag that makes every function here report "halted".
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal

from fortitude_agent.config import AgentConfig

Approval = Literal["confirm_each", "automatic"]
BreachKind = Literal["hard_limit_block", "daily_loss_hit", "missed_stop"]


@dataclass(frozen=True, slots=True)
class ApprovalState:
    state: Approval = "confirm_each"
    confirmed_trades: int = 0
    clean_since: datetime | None = None  # start of the current no-breach stretch
    earned_automatic_at: datetime | None = None
    stopped: bool = False


def start(now: datetime) -> ApprovalState:
    return ApprovalState(clean_since=now)


def confirmed_trade(s: ApprovalState) -> ApprovalState:
    return replace(s, confirmed_trades=s.confirmed_trades + 1)


def breach(s: ApprovalState, now: datetime) -> ApprovalState:
    """Back to confirm-each; the clean stretch and the trade count start again."""
    return ApprovalState(state="confirm_each", clean_since=now, stopped=s.stopped)


def earned(s: ApprovalState, now: datetime, cfg: AgentConfig) -> bool:
    if s.confirmed_trades >= cfg.unlock_trades:
        return True
    return s.clean_since is not None and now - s.clean_since >= timedelta(days=cfg.unlock_days)


def effective(
    s: ApprovalState, *, asked_for_automatic: bool, now: datetime, cfg: AgentConfig
) -> Approval:
    """What approval mode applies right now. Never automatic before it is earned and asked for."""
    if s.stopped:
        return "confirm_each"
    if asked_for_automatic and earned(s, now, cfg):
        return "automatic"
    return "confirm_each"


def stop(s: ApprovalState) -> ApprovalState:
    return replace(s, state="confirm_each", stopped=True)
