"""The limits he signs (K1), and the one direction they move in.

Every figure here matches a CHECK constraint in
``db/migrations/sql/0010_risk_and_stop.up.sql``, which sits at the default. So
the database already refuses a looser row; this refuses it earlier, with a
sentence, and names the field. Both halves are needed: the API answer has to be
a 422 with a reason, and the database has to hold the rule even if the API is
wrong.

Two fields run the other way round, which is the thing most easily got
backwards: a **longer** cooldown and **fewer** allowed stop-outs are the
stricter settings.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from fortitude_core.money import Paise
from fortitude_engine.risk.types import Limits

__all__ = [
    "AGENT_EXPIRY_DAYS",
    "DEFAULT_EXPIRY_DAYS",
    "LOWER_IS_TIGHTER",
    "RAISE_IS_TIGHTER",
    "LimitsTooLoose",
    "default_limits",
    "tighten_only",
]

DEFAULT_EXPIRY_DAYS: Final = 30
AGENT_EXPIRY_DAYS: Final = 14

LOWER_IS_TIGHTER: Final[tuple[str, ...]] = (
    "per_trade_loss_bps",
    "daily_loss_bps",
    "total_loss_bps",
    "account_daily_loss_bps",
    "max_leverage",
    "max_open_positions",
    "max_trades_per_day",
    "max_stopouts_per_day",
)

RAISE_IS_TIGHTER: Final[tuple[str, ...]] = ("cooldown_after_stop_min",)

#: The defaults, which are also the ceilings. A row may sit at or inside them.
CEILINGS: Final[dict[str, object]] = {
    "per_trade_loss_bps": 200,
    "daily_loss_bps": 500,
    "total_loss_bps": 1500,
    "account_daily_loss_bps": 800,
    "max_leverage": Decimal(5),
    "max_open_positions": 3,
    "max_trades_per_day": 5,
    "max_stopouts_per_day": 2,
}

FLOORS: Final[dict[str, object]] = {"cooldown_after_stop_min": 30}


class LimitsTooLoose(ValueError):
    """A proposed limit is looser than the current one, or than the default.

    The message names the field, because "Limits can only be tightened here" on
    its own tells him nothing about which one he moved.
    """


def default_limits(
    budget_paise: Paise,
    *,
    scope: Literal["account", "strategy_run", "agent", "manual"] = "manual",
    scope_id: UUID | None = None,
    signed_at: datetime | None = None,
) -> Limits:
    """The table he is shown at switch-on, at its defaults.

    An agent's limits expire in 14 days rather than 30 (K1), because an agent
    left running is the thing most likely to still be trading a view he has
    changed his mind about.
    """
    days = AGENT_EXPIRY_DAYS if scope == "agent" else DEFAULT_EXPIRY_DAYS
    return Limits(
        budget_paise=budget_paise,
        scope=scope,
        scope_id=scope_id,
        signed_at=signed_at,
        expires_at=signed_at + timedelta(days=days) if signed_at else None,
    )


def tighten_only(current: Limits, proposed: Limits) -> Limits:
    """Return ``proposed`` if every field is at or inside ``current``.

    Raises :class:`LimitsTooLoose` naming the first field that was widened.
    Loosening is not refused because it is unusual — it is refused because this
    path has no signature on it. K1 allows widening only with a fresh signature,
    in the app, and for the total loss limit only after 24 hours.
    """
    for field in LOWER_IS_TIGHTER:
        new = getattr(proposed, field)
        old = getattr(current, field)
        ceiling = CEILINGS[field]
        if new > old:
            raise LimitsTooLoose(
                f"{field} would go from {old} to {new}. Limits can only be "
                "tightened here; widening needs a fresh signature in the app."
            )
        if new > ceiling:
            raise LimitsTooLoose(
                f"{field} of {new} is above the {ceiling} default, which is also the ceiling."
            )

    for field in RAISE_IS_TIGHTER:
        new = getattr(proposed, field)
        old = getattr(current, field)
        floor = FLOORS[field]
        if new < old:
            raise LimitsTooLoose(
                f"{field} would go from {old} to {new}. A shorter cooldown is "
                "looser, and this path only tightens."
            )
        if new < floor:
            raise LimitsTooLoose(
                f"{field} of {new} is below the {floor} default, which is also the floor."
            )

    if int(proposed.budget_paise) <= 0:
        raise LimitsTooLoose("a budget of zero cannot be signed")

    return replace(proposed, version=current.version + 1)
