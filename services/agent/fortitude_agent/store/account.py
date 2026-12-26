"""``AccountView``: his positions, what the agent has used of the mandate, who owns what.

Bound to one user, because ``positions``, ``trade_cards`` and ``agents`` are
owner-scoped by row-level security and the scope is set from that user on every
call. A call that names someone else is refused here, and would find no rows in
the database anyway.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal
from typing import Literal

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import EventTrade, OwnerKind, Position
from fortitude_agent.mandate import MandateUsage
from fortitude_agent.ports import Clock
from fortitude_agent.store.db import AgentDb
from fortitude_agent.store.market import db_kind
from fortitude_core.timeutil import trading_day, trading_day_bounds

_POSITIONS = """
select i.symbol, p.size_contracts, p.avg_entry, p.owner_kind,
       coalesce(pl.mark, pl.last, p.avg_entry) as mark,
       (select o.stop_price from orders o
         where o.bracket_id = p.protecting_bracket_id and o.role in ('stop', 'protective_stop')
         order by o.created_at desc limit 1) as stop_price,
       (select o.leverage from orders o
         where o.bracket_id = p.protecting_bracket_id and o.role = 'entry'
         order by o.created_at limit 1) as leverage,
       i.contract_value,
       (select rate from fx_rates where pair = 'USDINR' order by ts desc limit 1) as usdinr
  from positions p
  join instruments i on i.id = p.instrument_id
  left join prices_latest pl on pl.instrument_id = i.id
 where p.closed_at is null and p.size_contracts <> 0 and p.env = 'paper'
 order by p.opened_at
"""

_USAGE = """
select
  (select count(*) from positions
    where owner_kind = 'agent' and owner_id = %s and closed_at is null
      and size_contracts <> 0 and env = 'paper')                         as open_positions,
  (select count(*) from trade_cards
    where owner_kind = 'agent' and owner_id = %s and env = 'paper'
      and status in ('approved', 'sent')
      and created_at >= %s and created_at < %s)                          as trades_today,
  (select coalesce(-sum(realised_paise), 0) from positions
    where owner_kind = 'agent' and owner_id = %s and env = 'paper'
      and closed_at >= %s and closed_at < %s)                            as net_loss_today,
  (select coalesce(-sum(realised_paise), 0) from positions
    where owner_kind = 'agent' and owner_id = %s and env = 'paper'
      and closed_at is not null)                                         as net_loss_total,
  (select paused_until from agents where id = %s)                        as paused_until
"""

_OWNER = """
select p.owner_kind
  from positions p join instruments i on i.id = p.instrument_id
 where i.symbol = %s and p.closed_at is null and p.size_contracts <> 0 and p.env = 'paper'
 limit 1
"""

# His own trades near past events, from his positions: opened within the window
# after the event and since closed, with the P&L the position realised. Fills
# carry price, size and fee but no P&L, so the position is the unit that has the
# rupee figure the card needs.
_EVENT_TRADES = """
select i.symbol, e.ts as event_ts, p.opened_at as fill_ts, p.realised_paise
  from calendar_events e
  join positions p on p.opened_at >= e.ts
                  and p.opened_at < e.ts + make_interval(mins => %s)
                  and p.closed_at is not null and p.env = 'paper'
  join instruments i on i.id = p.instrument_id
 where e.kind = %s and e.ts < %s and i.symbol = any(%s)
 order by e.ts desc
 limit 200
"""


class PgAccountView:
    def __init__(self, db: AgentDb, user_id: str, clock: Clock, cfg: AgentConfig) -> None:
        self._db, self._user, self._clock, self._cfg = db, user_id, clock, cfg

    def positions(self, user_id: str) -> list[Position]:
        self._mine(user_id)
        out: list[Position] = []
        for r in self._db.all(_POSITIONS, user_id=self._user):
            if r["usdinr"] is None:
                continue  # no rate, no rupee figure (rule 1): left out rather than guessed
            size = int(r["size_contracts"])
            entry = Decimal(r["avg_entry"])
            per_unit = Decimal(r["contract_value"]) * Decimal(r["usdinr"])
            leverage = Decimal(r["leverage"]) if r["leverage"] else Decimal(1)  # fail closed
            margin = (abs(size) * entry * per_unit * 100 / leverage).to_integral_value(
                rounding=ROUND_FLOOR
            )
            kind: OwnerKind = r["owner_kind"]
            out.append(
                Position(
                    instrument=r["symbol"],
                    side="long" if size > 0 else "short",
                    size=abs(size),
                    entry_price=entry,
                    mark_price=Decimal(r["mark"]),
                    stop_price=Decimal(r["stop_price"]) if r["stop_price"] else entry,
                    owner_kind=kind,
                    rupees_per_unit=per_unit,
                    margin_paise=int(margin),
                )
            )
        return out

    def usage(self, agent_id: str) -> MandateUsage:
        day_start, day_end = trading_day_bounds(trading_day(self._clock.now()))
        row = self._db.one(
            _USAGE,
            (
                agent_id,
                agent_id,
                day_start,
                day_end,
                agent_id,
                day_start,
                day_end,
                agent_id,
                agent_id,
            ),
            user_id=self._user,
        )
        assert row is not None  # a SELECT of scalar subqueries always returns a row
        margin = sum(p.margin_paise for p in self.positions(self._user) if p.owner_kind == "agent")
        return MandateUsage(
            open_positions=int(row["open_positions"]),
            trades_today=int(row["trades_today"]),
            margin_in_use_paise=margin,
            realised_loss_today_paise=max(0, int(row["net_loss_today"])),
            realised_loss_total_paise=max(0, int(row["net_loss_total"])),
            paused_until=row["paused_until"],
        )

    def own_event_trades(
        self, user_id: str, event_kind: str, symbols: list[str]
    ) -> list[EventTrade]:
        self._mine(user_id)
        rows = self._db.all(
            _EVENT_TRADES,
            (self._cfg.own_trade_window_minutes, db_kind(event_kind), self._clock.now(), symbols),
            user_id=self._user,
        )
        return [
            EventTrade(r["symbol"], r["event_ts"], r["fill_ts"], int(r["realised_paise"]))
            for r in rows
        ]

    def instrument_owner(
        self, user_id: str, symbol: str
    ) -> Literal["free", "agent", "manual", "strategy_run"]:
        self._mine(user_id)
        row = self._db.one(_OWNER, (symbol,), user_id=self._user)
        if row is None:
            return "free"
        owner: Literal["free", "agent", "manual", "strategy_run"] = row["owner_kind"]
        return owner

    def _mine(self, user_id: str) -> None:
        if user_id != self._user:
            raise PermissionError("this view is scoped to one user")
