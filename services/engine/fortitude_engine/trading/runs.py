"""A switched-on run as the trade service sees it: whose trade, under which limits (ADR 0015).

Loaded fresh from the database inside the transaction that acts on it, never
cached: a pause, an expiry or a new mandate must be seen by the very next trade.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.money import Paise
from fortitude_core.timeutil import to_ist
from fortitude_engine.orders.approval import QUIET_START_IST_HOUR, card_ttl, is_quiet_hour
from fortitude_engine.risk.types import Limits, Mandate

__all__ = [
    "MORNING_IST_HOUR",
    "RunOwner",
    "entry_deadline",
    "load_run",
    "settle_signal",
    "wait_until",
]

#: A signal raised in quiet hours waits until this hour, India time. (Assumption)
#: Quiet hours end at 07:00 and held alerts go out then; two hours to see it.
MORNING_IST_HOUR: Final = 9

Approval = Literal["confirm_each", "automatic"]


@dataclass(frozen=True, slots=True)
class RunOwner:
    """One run: its name for the trader, its state, its signed limits and mandate."""

    run_id: UUID
    user_id: UUID
    instrument_id: UUID
    name: str
    is_rule: bool
    daily: bool
    status: str
    approval_mode: Approval
    expires_at: datetime | None
    limits: Limits
    #: Set only when a signed, unexpired mandate says the same thing as the run.
    mandate_id: UUID | None
    mandate: Mandate | None

    @property
    def source_kind(self) -> Literal["strategy", "rules"]:
        return "rules" if self.is_rule else "strategy"

    @property
    def noun(self) -> str:
        return "rule" if self.is_rule else "strategy"

    def may_enter(self, now: datetime) -> bool:
        return self.status == "running" and (self.expires_at is None or now < self.expires_at)


_RUN: Final = text(
    """
    select r.id, r.user_id, r.instrument_id, r.status, r.approval_mode, r.expires_at,
           coalesce(c.name, s.name) as name, r.strategy_version_id is not null as is_rule,
           coalesce(c.spec, v.spec) ->> 'timeframe' as timeframe,
           l.budget_paise, l.version, l.per_trade_loss_bps, l.daily_loss_bps, l.total_loss_bps,
           l.account_daily_loss_bps, l.max_leverage, l.max_open_positions, l.max_trades_per_day,
           l.cooldown_after_stop_min, l.max_stopouts_per_day, l.expires_at as limits_expire,
           l.signed_at, m.id as mandate_id, m.body as mandate_body
      from strategy_runs r
      join risk_limits l on l.id = r.risk_limits_id
      left join strategy_catalogue c on c.id = r.catalogue_id
      left join strategy_versions v on v.id = r.strategy_version_id
      left join strategies s on s.id = v.strategy_id
      left join lateral (
        select id, body from mandates
         where strategy_run_id = r.id and user_id = r.user_id and status = 'signed'
           and (expires_at is null or expires_at > :now)
         order by version desc limit 1) m on true
     where r.id = :run and r.user_id = :user and r.mode = 'paper'
    """
)


async def load_run(
    conn: AsyncConnection, *, user_id: UUID, run_id: UUID, now: datetime
) -> RunOwner | None:
    """The run as it stands now, or None when this trader has no such run."""
    r = (await conn.execute(_RUN, {"run": run_id, "user": user_id, "now": now})).first()
    if r is None:
        return None
    instrument_id = UUID(str(r.instrument_id))
    body: dict[str, Any] = r.mandate_body or {}
    # A mandate signed for "ask me" does not authorise "place trades for me".
    agrees = r.mandate_id is not None and body.get("approval") == r.approval_mode
    return RunOwner(
        run_id=UUID(str(r.id)),
        user_id=user_id,
        instrument_id=instrument_id,
        name=r.name or "",
        is_rule=bool(r.is_rule),
        daily=(r.timeframe or "1d") == "1d",
        status=r.status,
        approval_mode=r.approval_mode,
        expires_at=r.expires_at,
        limits=Limits(
            budget_paise=Paise(int(r.budget_paise)),
            scope="strategy_run",
            version=r.version,
            per_trade_loss_bps=r.per_trade_loss_bps,
            daily_loss_bps=r.daily_loss_bps,
            total_loss_bps=r.total_loss_bps,
            account_daily_loss_bps=r.account_daily_loss_bps,
            max_leverage=r.max_leverage,
            max_open_positions=r.max_open_positions,
            max_trades_per_day=r.max_trades_per_day,
            cooldown_after_stop_min=r.cooldown_after_stop_min,
            max_stopouts_per_day=r.max_stopouts_per_day,
            expires_at=r.limits_expire,
            signed_at=r.signed_at,
        ),
        mandate_id=UUID(str(r.mandate_id)) if agrees else None,
        mandate=Mandate(
            instrument_ids=frozenset({instrument_id}),
            max_leverage=Decimal(str(body["max_leverage"])) if "max_leverage" in body else None,
        )
        if agrees
        else None,
    )


def entry_deadline(decided_at: datetime, *, daily: bool) -> datetime:
    """The last moment an entry decided then may be placed without him (K4)."""
    return decided_at + card_ttl("daily" if daily else "intraday")


def wait_until(decided_at: datetime, *, daily: bool) -> datetime:
    """How long a signal waits for him: a card's life, or the morning after quiet hours."""
    end = entry_deadline(decided_at, daily=daily)
    if not is_quiet_hour(decided_at):
        return end
    local = to_ist(decided_at)
    day = local + timedelta(days=1) if local.hour >= QUIET_START_IST_HOUR else local
    return max(end, day.replace(hour=MORNING_IST_HOUR, minute=0, second=0, microsecond=0))


async def settle_signal(
    conn: AsyncConnection,
    signal_id: UUID,
    status: str,
    *,
    now: datetime,
    code: str | None = None,
    note: str | None = None,
    card_id: UUID | None = None,
    until: datetime | None = None,
) -> None:
    """Move a signal on, with the one plain sentence the Automate screen shows."""
    await conn.execute(
        text(
            "update strategy_signals set status = :s, reason_code = :c, note = :n, "
            "trade_card_id = coalesce(cast(:card as uuid), trade_card_id), "
            "wait_until = coalesce(cast(:until as timestamptz), wait_until), "
            "settled_at = case when :s in ('pending', 'waiting') then null "
            "else cast(:now as timestamptz) end where id = :id"
        ),
        {
            "s": status,
            "c": code,
            "n": note,
            "card": card_id,
            "until": until,
            "now": now,
            "id": signal_id,
        },
    )
