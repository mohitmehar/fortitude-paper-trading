"""His account limits' one write, over Postgres (K1).

Mixed into ``store_pg._PgUser``; runs as ``fortitude_app`` under forced RLS,
and names ``user_id`` in every statement as well. An insert only: a version is
superseded by the next one, never edited (``store_limits``).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_api.store_trader import RiskLimitRow

__all__ = ["PgUserLimitsWrite"]

# The account scope has no scope_id, and NULLs are distinct to the table's
# unique key, so the advisory lock is what keeps two versions from sharing a
# number. `hashtextextended` of the user id plus a fixed salt names the lock.
_LOCK = "select pg_advisory_xact_lock(hashtextextended('risk_limits:account:' || :u, 0))"

_INSERT = """
insert into risk_limits
  (user_id, scope, scope_id, version, budget_paise, per_trade_loss_bps, daily_loss_bps,
   total_loss_bps, account_daily_loss_bps, max_leverage, max_open_positions,
   max_trades_per_day, cooldown_after_stop_min, max_stopouts_per_day, expires_at, signed_at)
values
  (:u, 'account', null,
   (select coalesce(max(version), 0) + 1 from risk_limits
     where user_id = :u and scope = 'account' and scope_id is null),
   :budget, :per_trade, :daily, :total, :acct_day, :lev, :open, :trades, :cooldown,
   :stopouts, null, :now)
returning version
"""


class PgUserLimitsWrite:
    conn: AsyncConnection
    user_id: UUID

    async def lock_account_limits(self) -> None:
        await self.conn.execute(text(_LOCK), {"u": str(self.user_id)})

    async def insert_account_limits(self, row: RiskLimitRow, *, now: datetime) -> int:
        version = (
            await self.conn.execute(
                text(_INSERT),
                {
                    "u": self.user_id,
                    "budget": row.budget_paise,
                    "per_trade": row.per_trade_loss_bps,
                    "daily": row.daily_loss_bps,
                    "total": row.total_loss_bps,
                    "acct_day": row.account_daily_loss_bps,
                    "lev": row.max_leverage,
                    "open": row.max_open_positions,
                    "trades": row.max_trades_per_day,
                    "cooldown": row.cooldown_after_stop_min,
                    "stopouts": row.max_stopouts_per_day,
                    "now": now,
                },
            )
        ).scalar_one()
        return int(version)
