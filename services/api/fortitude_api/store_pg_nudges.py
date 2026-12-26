"""The nudges' SQL, for the Postgres store (T12).

Mixed into ``_PgUser``. Runs as ``fortitude_app`` under forced RLS, and every
query names ``user_id`` as well, so the scope does not rest on the policy alone.
No query here aggregates across users (spec 04: never pooled).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_api.store_nudges import CardBrief, PastTrade

__all__ = ["PgUserNudges"]

# His manual positions, open or recently closed, with the card each came from.
# The entry is reached through the bracket that protected the position, the way
# the trades export reaches it (store_pg_reporting._CLOSED_SQL).
_HISTORY_SQL = """
select p.id as position_id,
       i.symbol,
       coalesce(eo.side, case when p.size_contracts < 0 then 'short' else 'long' end) as side,
       p.opened_at,
       p.closed_at,
       c.max_loss_paise as risk_paise,
       case when p.closed_at is null then null
            else p.realised_paise - p.fees_paise - p.gst_paise - p.funding_paise
       end as result_paise,
       p.exit_reason,
       case when p.closed_at is null then p.unrealised_paise else 0 end as unrealised_paise,
       p.avg_entry,
       coalesce(nullif(p.peak_contracts, 0), nullif(abs(p.size_contracts), 0),
                eo.filled_contracts) as contracts,
       i.contract_value,
       eo.leverage,
       (select f.fx_rate from fills f
         where f.order_id = eo.id and f.user_id = :u and f.fx_rate is not null
         order by f.ts limit 1) as fx_rate
  from positions p
  join instruments i on i.id = p.instrument_id
  left join brackets b on b.id = p.protecting_bracket_id and b.user_id = :u
  left join orders eo on eo.id = b.entry_order_id and eo.user_id = :u
  left join trade_cards c on c.id = eo.trade_card_id and c.user_id = :u
 where p.user_id = :u
   and p.env = 'paper'
   and p.owner_kind = 'manual'
   and (p.closed_at is null or p.closed_at >= :since)
 order by p.opened_at
"""

_TAG_OPEN_SQL = """
insert into trade_pattern_tags (user_id, position_id, pattern, tagged_at)
select :u, p.id, :pattern, :now
  from positions p
 where p.user_id = :u and p.env = 'paper' and p.closed_at is null
   and p.instrument_id = :i
on conflict (position_id, pattern) do nothing
"""

_TAG_OPEN_BY_SYMBOL_SQL = """
insert into trade_pattern_tags (user_id, position_id, pattern, tagged_at)
select :u, p.id, :pattern, :now
  from positions p
  join instruments i on i.id = p.instrument_id
 where p.user_id = :u and p.env = 'paper' and p.closed_at is null
   and i.symbol = :s
on conflict (position_id, pattern) do nothing
"""


def _margin_paise(r: Any) -> int | None:
    """Entry price x contracts x contract value x fx / leverage, in paise, rounded down."""
    values = (r.avg_entry, r.contracts, r.contract_value, r.fx_rate, r.leverage)
    if any(v is None for v in values):
        return None
    leverage = Decimal(r.leverage)
    if leverage <= 0:
        return None
    rupees = (
        Decimal(r.avg_entry)
        * Decimal(int(r.contracts))
        * Decimal(r.contract_value)
        * Decimal(r.fx_rate)
        / leverage
    )
    return int((rupees * 100).to_integral_value(rounding=ROUND_FLOOR))


def _trade(r: Any) -> PastTrade:
    return PastTrade(
        position_id=r.position_id,
        symbol=str(r.symbol),
        side="short" if r.side == "short" else "long",
        opened_at=r.opened_at,
        closed_at=r.closed_at,
        risk_paise=None if r.risk_paise is None else int(r.risk_paise),
        result_paise=None if r.result_paise is None else int(r.result_paise),
        exit_reason=r.exit_reason,
        unrealised_paise=int(r.unrealised_paise or 0),
        margin_paise=_margin_paise(r),
    )


class PgUserNudges:
    conn: AsyncConnection
    user_id: UUID

    async def _nrows(self, sql: str, params: Mapping[str, Any]) -> list[Any]:
        return list((await self.conn.execute(text(sql), dict(params))).all())

    async def nudge_history(self, since: datetime) -> list[PastTrade]:
        rows = await self._nrows(_HISTORY_SQL, {"u": self.user_id, "since": since})
        return [_trade(r) for r in rows]

    async def nudge_tags(self) -> Mapping[str, frozenset[UUID]]:
        rows = await self._nrows(
            "select pattern, position_id from trade_pattern_tags "
            "where user_id = :u and cleared_at is null",
            {"u": self.user_id},
        )
        out: dict[str, set[UUID]] = {}
        for r in rows:
            out.setdefault(str(r.pattern), set()).add(r.position_id)
        return {k: frozenset(v) for k, v in out.items()}

    async def _tag(
        self, sql: str, key: str, value: Any, patterns: Sequence[str], now: datetime
    ) -> int:
        made = 0
        for pattern in patterns:
            result = await self.conn.execute(
                text(sql), {"u": self.user_id, key: value, "pattern": pattern, "now": now}
            )
            made += int(getattr(result, "rowcount", 0) or 0)
        return made

    async def tag_open_position(
        self, instrument_id: UUID, patterns: Sequence[str], now: datetime
    ) -> int:
        return await self._tag(_TAG_OPEN_SQL, "i", instrument_id, patterns, now)

    async def tag_open_position_by_symbol(
        self, symbol: str, patterns: Sequence[str], now: datetime
    ) -> int:
        return await self._tag(_TAG_OPEN_BY_SYMBOL_SQL, "s", symbol, patterns, now)

    async def nudge_fewer(self) -> frozenset[str]:
        rows = await self._nrows(
            "select pattern from nudge_preferences where user_id = :u and fewer",
            {"u": self.user_id},
        )
        return frozenset(str(r.pattern) for r in rows)

    async def set_nudge_fewer(self, pattern: str, fewer: bool, now: datetime) -> None:
        await self.conn.execute(
            text(
                "insert into nudge_preferences (user_id, pattern, fewer, updated_at) "
                "values (:u, :p, :f, :now) "
                "on conflict (user_id, pattern) do update "
                "set fewer = excluded.fewer, updated_at = excluded.updated_at"
            ),
            {"u": self.user_id, "p": pattern, "f": fewer, "now": now},
        )

    async def card_brief(self, card_id: UUID) -> CardBrief | None:
        row = (
            await self.conn.execute(
                text(
                    "select c.id, c.instrument_id, i.symbol, c.side, c.max_loss_paise, "
                    "c.source_kind from trade_cards c join instruments i on i.id = c.instrument_id "
                    "where c.id = :c and c.user_id = :u"
                ),
                {"c": card_id, "u": self.user_id},
            )
        ).first()
        if row is None:
            return None
        return CardBrief(
            card_id=row.id,
            instrument_id=row.instrument_id,
            symbol=str(row.symbol),
            side="short" if row.side == "short" else "long",
            max_loss_paise=int(row.max_loss_paise),
            source_kind=str(row.source_kind),
        )

    async def record_nudge_choice(
        self,
        *,
        card_id: UUID,
        pattern: str,
        action: str,
        wording_source: str,
        cost: Sequence[Mapping[str, Any]],
        now: datetime,
    ) -> None:
        await self.conn.execute(
            text(
                "insert into nudge_events (user_id, card_id, pattern, wording_source, action, "
                "cost_json, created_at) values (:u, :c, :p, :w, :a, cast(:cost as jsonb), :now)"
            ),
            {
                "u": self.user_id,
                "c": card_id,
                "p": pattern,
                "w": wording_source,
                "a": action,
                "cost": json.dumps([dict(part) for part in cost]),
                "now": now,
            },
        )

    async def nudge_hold_since(self, card_id: UUID, since: datetime) -> datetime | None:
        row = (
            await self.conn.execute(
                text(
                    "select max(created_at) as at from nudge_events "
                    "where user_id = :u and card_id = :c and action = 'wait_30' "
                    "and created_at > :since"
                ),
                {"u": self.user_id, "c": card_id, "since": since},
            )
        ).first()
        return None if row is None else row.at
