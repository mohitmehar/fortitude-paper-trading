"""Tighten one of his account limits (K1, ``PUT /v1/limits``). Tighter only.

Four limits can be moved from the limits screen: the most he can lose on one
trade, the most in a day, how many trades can be open at once and how many he
can open in a day. Each move writes a new ``scope = 'account'`` version of
``risk_limits`` and a ``limits.signed`` audit row with the old and new values,
in one transaction (rule 6). The engine reads the newest version at every card
build and again just before an order goes out, so the tighter figure holds
from the very next check.

Loosening is refused with one plain sentence and logged (``limits.refused``),
because the beta has no way to loosen a limit (spec 02, K1: "PUT with a looser
value: refused 422 and logged"). The engine's own ``tighten_only`` checks the
whole row again before it is written, and the database's CHECKs hold the
ceilings under both.

A rupee limit is stored as basis points of the account. The figure he picks is
turned into basis points **rounded down**, so what is stored is never looser
than what he chose; the answer says the exact figure that now applies.

Starting again (``account.reset_paper_account``) keeps the percentages he chose
and re-bases them on the new amount: ``rebase_for_reset``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal

import structlog

from fortitude_api import k1
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_api.store_trader import RiskLimitRow
from fortitude_core.audit import Actor, Subject
from fortitude_core.money import Paise, format_paise
from fortitude_engine.risk.limits import LimitsTooLoose, tighten_only
from fortitude_engine.risk.types import Limits

__all__ = [
    "LIMIT_KEYS",
    "LimitKey",
    "Refusal",
    "current_limits",
    "per_trade_after_reset",
    "rebase_for_reset",
    "tighten",
]

_log = structlog.get_logger(__name__)

LimitKey = Literal["per_trade", "day", "open", "trades"]
LIMIT_KEYS: tuple[LimitKey, ...] = ("per_trade", "day", "open", "trades")

_NAMES: dict[LimitKey, str] = {
    "per_trade": "The most you can lose on one trade",
    "day": "The most you can lose in a day",
    "open": "Trades open at once",
    "trades": "New trades in a day",
}

LOOSER = "Loosening a limit is not available in the beta, so this one stays at {now}."
SAME = "That is already your limit. Pick a lower figure to tighten it."
TOO_LOW = "The lowest this can go is {floor}."
DAY_UNDER_TRADE = (
    "Your daily limit cannot be lower than the most you can lose on one trade, which is {trade}."
)
NO_ACCOUNT = "Finish the first steps to open your paper account."


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why a tighten was refused. Raised after the transaction, so its log row stays."""

    message: str
    code: str


def _standard(budget_paise: int) -> RiskLimitRow:
    return RiskLimitRow(
        scope="account",
        budget_paise=budget_paise,
        per_trade_loss_bps=k1.PER_TRADE_BPS,
        daily_loss_bps=k1.DAILY_BPS,
        total_loss_bps=k1.TOTAL_BPS,
        account_daily_loss_bps=k1.ACCOUNT_DAILY_BPS,
        max_leverage=k1.MAX_LEVERAGE,
        max_open_positions=k1.MAX_OPEN,
        max_trades_per_day=k1.MAX_TRADES,
        cooldown_after_stop_min=k1.COOLDOWN_MIN,
        max_stopouts_per_day=k1.MAX_STOPOUTS,
        signed_at=None,
    )


async def current_limits(tx: UserTx) -> RiskLimitRow | None:
    """His newest account version, or the standard set on his account. None: no account."""
    signed = await tx.account_limits()
    if signed is not None:
        return signed
    acct = await tx.get_paper_account()
    return None if acct is None else _standard(acct.starting_paise)


def _engine(row: RiskLimitRow, version: int) -> Limits:
    return Limits(
        budget_paise=Paise(row.budget_paise),
        scope="account",
        version=version,
        per_trade_loss_bps=row.per_trade_loss_bps,
        daily_loss_bps=row.daily_loss_bps,
        total_loss_bps=row.total_loss_bps,
        account_daily_loss_bps=row.account_daily_loss_bps,
        max_leverage=row.max_leverage,
        max_open_positions=row.max_open_positions,
        max_trades_per_day=row.max_trades_per_day,
        cooldown_after_stop_min=row.cooldown_after_stop_min,
        max_stopouts_per_day=row.max_stopouts_per_day,
    )


def _rupees(paise: int) -> str:
    return format_paise(Paise(paise), whole=paise % 100 == 0)


def _value_of(row: RiskLimitRow, key: LimitKey) -> int:
    if key == "per_trade":
        return k1.loss_paise(row.budget_paise, row.per_trade_loss_bps)
    if key == "day":
        return k1.loss_paise(row.budget_paise, row.daily_loss_bps)
    if key == "open":
        return row.max_open_positions
    return row.max_trades_per_day


def _shown(key: LimitKey, value: int) -> str:
    return _rupees(value) if key in ("per_trade", "day") else str(value)


def _propose(ctx: Ctx, row: RiskLimitRow, key: LimitKey, value: int) -> RiskLimitRow | Refusal:
    now_value = _value_of(row, key)
    if value > now_value:
        return Refusal(LOOSER.format(now=_shown(key, now_value)), "looser")
    if value == now_value:
        return Refusal(SAME, "unchanged")
    if key in ("open", "trades"):
        if value < 1:
            return Refusal(TOO_LOW.format(floor="1"), "too_low")
        if key == "open":
            return replace(row, max_open_positions=value)
        return replace(row, max_trades_per_day=value)

    floor = ctx.config.limits_min_loss_paise
    if key == "day":
        floor = max(floor, k1.loss_paise(row.budget_paise, row.per_trade_loss_bps))
    if value < floor:
        if key == "day" and floor > ctx.config.limits_min_loss_paise:
            return Refusal(DAY_UNDER_TRADE.format(trade=_rupees(floor)), "too_low")
        return Refusal(TOO_LOW.format(floor=_rupees(floor)), "too_low")
    # Rounded down: what is stored is never looser than what he picked.
    bps = value * 10_000 // row.budget_paise
    current_bps = row.per_trade_loss_bps if key == "per_trade" else row.daily_loss_bps
    if bps < 1:
        return Refusal(TOO_LOW.format(floor=_rupees(floor)), "too_low")
    if bps >= current_bps:
        return Refusal(SAME, "unchanged")
    if key == "per_trade":
        return replace(row, per_trade_loss_bps=bps)
    return replace(row, daily_loss_bps=max(bps, row.per_trade_loss_bps))


async def tighten(ctx: Ctx, tx: UserTx, key: LimitKey, value: int) -> dict[str, Any] | Refusal:
    """Write the tighter version, or say why not. A refusal is logged, never raised here.

    The route raises the refusal once this transaction has committed, so the
    ``limits.refused`` row survives the 422.
    """
    await require_gate_complete(ctx, tx)
    await tx.lock_account_limits()
    row = await current_limits(tx)
    if row is None:
        raise ServiceError(409, NO_ACCOUNT, code="no_account")
    actor = Actor("user", str(tx.user_id))
    subject = Subject("risk_limits", f"account:{tx.user_id}")
    proposed = _propose(ctx, row, key, value)
    if not isinstance(proposed, Refusal):
        # The engine's own rule, on the whole row: nothing may move the other way.
        try:
            tighten_only(_engine(row, 1), _engine(proposed, 1))
        except LimitsTooLoose:
            proposed = Refusal(LOOSER.format(now=_shown(key, _value_of(row, key))), "looser")
    if isinstance(proposed, Refusal):
        detail = {"limit": key, "asked": value, "now": _value_of(row, key), "why": proposed.code}
        await tx.audit(
            actor=actor,
            action="limits.refused",
            subject=subject,
            inputs=detail,
            payload=detail,
            user_id=tx.user_id,
        )
        _log.info("limits.refused", **detail)
        return proposed

    now = ctx.now()
    version = await tx.insert_account_limits(proposed, now=now)
    old_value, new_value = _value_of(row, key), _value_of(proposed, key)
    detail = {
        "scope": "account",
        "version": version,
        "limit": key,
        "old": old_value,
        "new": new_value,
        "budget_paise": proposed.budget_paise,
    }
    await tx.audit(
        actor=actor,
        action="limits.signed",
        subject=subject,
        inputs={"limit": key, "asked": value},
        payload={**detail, "old_row": _bps(row), "new_row": _bps(proposed)},
        user_id=tx.user_id,
    )
    await tx.emit(
        "limits_signed",
        screen_id="S27",
        props={"scope": "account", "version": version, "limit": key},
    )
    return {
        "limit": key,
        "name": _NAMES[key],
        "old": old_value,
        "new": new_value,
        "money": key in ("per_trade", "day"),
        "version": version,
        "signed_at": now.isoformat(),
        "message": f"{_NAMES[key]} is now {_shown(key, new_value)}, from {_shown(key, old_value)}. "
        "Every new order is checked against it from now on.",
    }


def _bps(row: RiskLimitRow) -> dict[str, int]:
    return {
        "per_trade_loss_bps": row.per_trade_loss_bps,
        "daily_loss_bps": row.daily_loss_bps,
        "max_open_positions": row.max_open_positions,
        "max_trades_per_day": row.max_trades_per_day,
    }


def per_trade_after_reset(row: RiskLimitRow | None, new_paise: int) -> int:
    """The most he could lose on one trade after starting again with ``new_paise``."""
    bps = k1.PER_TRADE_BPS if row is None else row.per_trade_loss_bps
    return k1.loss_paise(new_paise, bps)


async def rebase_for_reset(tx: UserTx, new_paise: int, now: datetime) -> int | None:
    """Starting again: keep the percentages he chose, on the new amount.

    Only when he has tightened something (an account version exists); with none,
    the engine already sizes the standard limits from the account itself. Returns
    the new version, or None when there was nothing to re-base. Every percentage
    and count is copied unchanged, so the share of his account each limit allows
    is exactly what he chose; the rupees follow the account, as the standard
    limits do. Written in the reset's own transaction, with its audit row.
    """
    await tx.lock_account_limits()
    signed = await tx.account_limits()
    if signed is None or signed.budget_paise == new_paise:
        return None
    version = await tx.insert_account_limits(replace(signed, budget_paise=new_paise), now=now)
    await tx.audit(
        actor=Actor("user", str(tx.user_id)),
        action="limits.signed",
        subject=Subject("risk_limits", f"account:{tx.user_id}"),
        inputs={"reason": "paper_account.reset", "new_paise": new_paise},
        payload={
            "scope": "account",
            "version": version,
            "old_budget_paise": signed.budget_paise,
            "new_budget_paise": new_paise,
            "row": _bps(signed),
        },
        user_id=tx.user_id,
    )
    return version
