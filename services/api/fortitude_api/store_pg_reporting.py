"""Module 6's SQL, for the Postgres store.

Mixed into ``_PgUser`` and ``_PgAdmin``. A user method runs as ``fortitude_app``
under forced RLS; an admin method runs as ``fortitude_admin`` with its
column-level grants, so a query here that reached for ``ai_calls.output`` would
be refused by the database and not just by review.

The two one-query readouts (``order_trace.sql`` and ``bakeoff.sql``) are single
statements in their own files.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_api.admin_reports import BAKEOFF_SQL
from fortitude_api.store import PUSH_DEAD_AFTER_FAILS, FillExportRow
from fortitude_api.store_reporting import (
    AiCostRow,
    AlertRow,
    BakeoffRow,
    ClosedTrade,
    DayActivity,
    HealthInputs,
    KillState,
    OpenPosition,
    SummaryRow,
    TraderHealth,
)
from fortitude_api.why import TRACE_SQL, split_ref
from fortitude_core.audit import Accessor, Resource, log_access

__all__ = ["PgAdminReporting", "PgUserReporting"]

_ALERT_COLS = (
    "id, kind, severity, ignores_quiet_hours, title, body, deep_link, payload, "
    "created_at, push_sent_at, read_at, held"
)

_LIST_ALERTS = f"select {_ALERT_COLS} from alerts order by created_at desc limit :n"  # noqa: S608
_GET_ALERT = f"select {_ALERT_COLS} from alerts where id = :i"  # noqa: S608
_HELD_ALERTS = f"select {_ALERT_COLS} from alerts where held order by created_at"  # noqa: S608

_CLOSED_SQL = """
select p.id as trade_id,
       coalesce(eo.client_order_id, '') as order_id,
       i.display_name as instrument,
       -- Without a bracket, the side of the first fill that opened it: a guess
       -- from the result's sign would call every losing long a short.
       coalesce(
           eo.side,
           (select fo.side
              from fills ff join orders fo on fo.id = ff.order_id
             where fo.instrument_id = p.instrument_id
               and ff.ts >= p.opened_at and ff.ts <= p.closed_at
             order by ff.ts limit 1),
           'long'
       ) as direction,
       p.opened_at, p.closed_at,
       coalesce(cast(p.avg_entry as text), '') as entry_price,
       cast(p.exit_price as text) as exit_price,
       coalesce(p.peak_contracts, eo.filled_contracts, abs(p.size_contracts)) as contracts,
       coalesce(cast(eo.leverage as text), '1') as leverage,
       p.fees_paise, p.gst_paise, p.funding_paise,
       p.realised_paise as gross_paise,
       p.exit_reason,
       coalesce(c.source_kind, 'manual') as mode,
       coalesce(st.name, cat.name) as strategy_name,
       i.symbol,
       -- The exit leg: the last fill on this market before the close that was
       -- not an entry. The position's closed_at is that fill's own time.
       (select xo.client_order_id
          from fills xf join orders xo on xo.id = xf.order_id
         where xo.instrument_id = p.instrument_id and xo.role <> 'entry'
           and xf.ts >= p.opened_at and xf.ts <= p.closed_at
         order by xf.ts desc limit 1) as close_order_id
  from positions p
  join instruments i on i.id = p.instrument_id
  left join brackets b on b.id = p.protecting_bracket_id
  left join orders eo on eo.id = b.entry_order_id
  left join trade_cards c on c.id = eo.trade_card_id
  left join strategy_runs sr on c.owner_kind = 'strategy_run' and sr.id = c.owner_id
  left join strategy_versions sv on sv.id = sr.strategy_version_id
  left join strategies st on st.id = sv.strategy_id
  left join strategy_catalogue cat on cat.id = sr.catalogue_id
 where p.closed_at is not null
   and (cast(:s as timestamptz) is null or p.closed_at >= :s)
   and (cast(:e as timestamptz) is null or p.closed_at <= :e)
 order by p.closed_at desc
 limit :n
"""

# Active trader (PRD true-north): placed a trade, took a strategy action, or
# sent 3+ trading prompts in the window. The event names are an Assumption.
# Kept word-for-word the same as the `active` CTE in queries/bakeoff.sql.
_ACTIVE_SQL = """
select count(*) as n from (
  select o.user_id from orders o
   where o.role = 'entry' and o.created_at >= :s and o.created_at < :e
  union
  select e.user_id from events e
   where e.name in ('strategy_on', 'strategy_action') and e.ts >= :s and e.ts < :e
  union
  select e.user_id from events e
   where e.name = 'prompt_sent' and e.ts >= :s and e.ts < :e
   group by e.user_id having count(*) >= 3
) u
"""


def _alert(r: Any) -> AlertRow:
    payload = r.payload if isinstance(r.payload, dict) else json.loads(r.payload)
    return AlertRow(
        id=r.id,
        kind=r.kind,
        severity=r.severity,
        ignores_quiet_hours=r.ignores_quiet_hours,
        title=r.title,
        body=r.body,
        deep_link=r.deep_link,
        payload=payload,
        created_at=r.created_at,
        push_sent_at=r.push_sent_at,
        read_at=r.read_at,
        held=r.held,
    )


def _trade(r: Any) -> ClosedTrade:
    return ClosedTrade(
        trade_id=r.trade_id,
        order_id=r.order_id,
        instrument=r.instrument,
        direction=r.direction,
        opened_at=r.opened_at,
        closed_at=r.closed_at,
        entry_price=r.entry_price,
        exit_price=r.exit_price,
        contracts=int(r.contracts),
        leverage=r.leverage,
        fees_paise=int(r.fees_paise),
        gst_paise=int(r.gst_paise),
        funding_paise=int(r.funding_paise),
        gross_paise=int(r.gross_paise),
        exit_reason=r.exit_reason,
        mode=r.mode,
        strategy_name=r.strategy_name,
        symbol=r.symbol,
        close_order_id=r.close_order_id,
    )


class PgUserReporting:
    conn: AsyncConnection
    user_id: UUID

    # --- C1
    async def order_trace(self, order_ref: str) -> Mapping[str, Any] | None:
        oid, cid = split_ref(order_ref)
        row = (await self.conn.execute(text(TRACE_SQL), {"oid": oid, "cid": cid})).first()
        return None if row is None else dict(row._mapping)

    # --- N1, N2
    async def insert_alert(
        self,
        *,
        kind: str,
        severity: str,
        ignores_quiet_hours: bool,
        title: str,
        body: str,
        deep_link: str | None,
        payload: Mapping[str, Any],
        held: bool,
        now: datetime,
    ) -> UUID:
        row = (
            await self.conn.execute(
                text(
                    """
                    insert into alerts
                      (user_id, kind, severity, ignores_quiet_hours, title, body,
                       deep_link, payload, held, created_at)
                    values
                      (:u, :kind, :sev, :iq, :title, :body, :link,
                       cast(:payload as jsonb), :held, :now)
                    returning id
                    """
                ),
                {
                    "u": self.user_id,
                    "kind": kind,
                    "sev": severity,
                    "iq": ignores_quiet_hours,
                    "title": title,
                    "body": body,
                    "link": deep_link,
                    "payload": json.dumps(dict(payload), default=str),
                    "held": held,
                    "now": now,
                },
            )
        ).one()
        return row.id  # type: ignore[no-any-return]

    async def find_alert_by_dedupe(self, dedupe_key: str) -> UUID | None:
        row = (
            await self.conn.execute(
                text("select id from alerts where payload ->> 'dedupe_key' = :k limit 1"),
                {"k": dedupe_key},
            )
        ).first()
        return None if row is None else row.id

    async def list_alerts(self, limit: int) -> list[AlertRow]:
        rows = (
            await self.conn.execute(
                text(_LIST_ALERTS),
                {"n": limit},
            )
        ).all()
        return [_alert(r) for r in rows]

    async def get_alert(self, alert_id: UUID) -> AlertRow | None:
        row = (await self.conn.execute(text(_GET_ALERT), {"i": alert_id})).first()
        return None if row is None else _alert(row)

    async def mark_alert_read(self, alert_id: UUID, now: datetime) -> bool:
        row = (
            await self.conn.execute(
                text(
                    "update alerts set read_at = :n where id = :i and read_at is null returning id"
                ),
                {"i": alert_id, "n": now},
            )
        ).first()
        return row is not None

    async def held_alerts(self) -> list[AlertRow]:
        rows = (await self.conn.execute(text(_HELD_ALERTS))).all()
        return [_alert(r) for r in rows]

    async def release_alert(self, alert_id: UUID, *, pushed_at: datetime | None) -> None:
        await self.conn.execute(
            text(
                "update alerts set held = false, push_sent_at = coalesce(:t, push_sent_at) "
                "where id = :i"
            ),
            {"i": alert_id, "t": pushed_at},
        )

    async def unread_alert_count(self) -> int:
        row = (
            await self.conn.execute(text("select count(*) as n from alerts where read_at is null"))
        ).one()
        return int(row.n)

    async def global_kill_engaged(self) -> bool:
        row = (
            await self.conn.execute(
                text(
                    "select exists (select 1 from kill_switches "
                    "where scope = 'global' and engaged) as e"
                )
            )
        ).one()
        return bool(row.e)

    # --- C3, C4
    async def closed_trades(
        self, start: datetime | None, end: datetime | None, limit: int
    ) -> list[ClosedTrade]:
        rows = (
            await self.conn.execute(text(_CLOSED_SQL), {"s": start, "e": end, "n": limit})
        ).all()
        return [_trade(r) for r in rows]

    async def open_position_count(self) -> int:
        row = (
            await self.conn.execute(
                text(
                    "select count(*) as n from positions "
                    "where closed_at is null and size_contracts <> 0"
                )
            )
        ).one()
        return int(row.n)

    async def day_activity(self, start: datetime, end: datetime, day: date) -> DayActivity:
        closed = await self.closed_trades(start, end, 5000)
        opens = (
            await self.conn.execute(
                text(
                    """
                    select i.display_name as instrument,
                           case when p.size_contracts > 0 then 'long' else 'short' end as side,
                           abs(p.size_contracts) as contracts, p.protected, p.unrealised_paise
                      from positions p join instruments i on i.id = p.instrument_id
                     where p.closed_at is null and p.size_contracts <> 0
                     order by p.opened_at
                    """
                )
            )
        ).all()
        stop = (
            await self.conn.execute(
                text(
                    "select coalesce(sum(stopouts_today), 0) as n from guard_state "
                    "where trading_day = :d"
                ),
                {"d": day},
            )
        ).one()
        n_alerts = (
            await self.conn.execute(
                text("select count(*) as n from alerts where created_at >= :s and created_at < :e"),
                {"s": start, "e": end},
            )
        ).one()
        return DayActivity(
            closed=closed,
            open_positions=[
                OpenPosition(
                    instrument=o.instrument,
                    side=o.side,
                    contracts=int(o.contracts),
                    protected=bool(o.protected),
                    unrealised_paise=int(o.unrealised_paise),
                )
                for o in opens
            ],
            stopouts=int(stop.n),
            alerts=int(n_alerts.n),
        )

    async def get_summary(self, day: date) -> SummaryRow | None:
        row = (
            await self.conn.execute(
                text(
                    "select trading_day, body, built_at from daily_summaries where trading_day = :d"
                ),
                {"d": day},
            )
        ).first()
        if row is None:
            return None
        body = row.body if isinstance(row.body, dict) else json.loads(row.body)
        return SummaryRow(trading_day=row.trading_day, body=body, built_at=row.built_at)

    async def insert_summary(self, day: date, body: Mapping[str, Any], now: datetime) -> bool:
        row = (
            await self.conn.execute(
                text(
                    """
                    insert into daily_summaries (user_id, trading_day, body, built_at)
                    values (:u, :d, cast(:b as jsonb), :n)
                    on conflict (user_id, trading_day) do nothing
                    returning trading_day
                    """
                ),
                {"u": self.user_id, "d": day, "b": json.dumps(dict(body), default=str), "n": now},
            )
        ).first()
        return row is not None

    async def fills_for_export_between(
        self, start: datetime | None, end: datetime | None, limit: int
    ) -> list[Any]:
        rows = (
            await self.conn.execute(
                text(
                    """
                    select f.ts, f.order_id, i.display_name as instrument, o.side,
                           f.size_contracts, cast(f.price as text) as price, f.fee_paise,
                           f.liquidity
                      from fills f
                      join orders o on o.id = f.order_id
                      join instruments i on i.id = o.instrument_id
                     where (cast(:s as timestamptz) is null or f.ts >= :s)
                       and (cast(:e as timestamptz) is null or f.ts <= :e)
                     order by f.ts desc limit :n
                    """
                ),
                {"s": start, "e": end, "n": limit},
            )
        ).all()
        return [
            FillExportRow(
                ts=r.ts,
                order_id=r.order_id,
                instrument=r.instrument,
                side=r.side,
                contracts=r.size_contracts,
                price=r.price,
                fee_paise=int(r.fee_paise),
                liquidity=r.liquidity,
            )
            for r in rows
        ]


class PgAdminReporting:
    conn: AsyncConnection
    admin_id: UUID

    async def kill_state(self) -> KillState:
        row = (
            await self.conn.execute(
                text(
                    "select engaged, reason, engaged_by, engaged_at, released_at, released_by "
                    "from kill_switches where scope = 'global'"
                )
            )
        ).first()
        if row is None:
            return KillState(engaged=False)
        return KillState(
            engaged=row.engaged,
            reason=row.reason,
            engaged_by=row.engaged_by,
            engaged_at=row.engaged_at,
            released_at=row.released_at,
            released_by=row.released_by,
        )

    async def engage_kill(self, *, reason: str | None, now: datetime) -> bool:
        row = (
            await self.conn.execute(
                text(
                    """
                    insert into kill_switches (scope, engaged, reason, engaged_by, engaged_at)
                    values ('global', true, :reason, :by, :now)
                    on conflict ((true)) where scope = 'global' do update
                       set engaged = true, reason = excluded.reason,
                           engaged_by = excluded.engaged_by, engaged_at = excluded.engaged_at,
                           released_at = null, released_by = null
                     where kill_switches.engaged = false
                    returning id
                    """
                ),
                {"reason": reason, "by": str(self.admin_id), "now": now},
            )
        ).first()
        if row is None:
            return False
        # Delivered when this transaction commits, never before: the engine hears
        # about the switch exactly when the row is visible to it.
        await self.conn.execute(text("select pg_notify('fortitude_stop', 'global')"))
        return True

    async def release_kill(self, *, reason: str, now: datetime) -> bool:
        row = (
            await self.conn.execute(
                text(
                    "update kill_switches set engaged = false, released_at = :now, "
                    "released_by = :by where scope = 'global' and engaged returning id"
                ),
                {"by": str(self.admin_id), "now": now},
            )
        ).first()
        return row is not None

    async def alert_every_trader(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        deep_link: str | None,
        payload: Mapping[str, Any],
        now: datetime,
    ) -> list[UUID]:
        rows = (
            await self.conn.execute(
                text(
                    """
                    insert into alerts
                      (user_id, kind, severity, ignores_quiet_hours, title, body,
                       deep_link, payload, created_at)
                    select u.id, :kind, 'critical', true, :title, :body, :link,
                           cast(:payload as jsonb), :now
                      from users u where u.status = 'active' and u.role = 'user'
                    returning user_id
                    """
                ),
                {
                    "kind": kind,
                    "title": title,
                    "body": body,
                    "link": deep_link,
                    "payload": json.dumps(dict(payload), default=str),
                    "now": now,
                },
            )
        ).all()
        return [r.user_id for r in rows]

    async def log_access_for(self, user_ids: Sequence[UUID], purpose: str, resource: str) -> None:
        for uid in user_ids:
            await log_access(
                self.conn,
                user_id=uid,
                accessor=Accessor("admin", str(self.admin_id)),
                resource=Resource(resource, str(uid)),
                purpose=purpose,
            )

    async def _exists(self, name: str) -> bool:
        row = (
            await self.conn.execute(text("select to_regclass(:n) is not null as e"), {"n": name})
        ).one()
        return bool(row.e)

    async def health_inputs(self, now: datetime) -> HealthInputs:
        c = self.conn
        unprotected = (
            await c.execute(
                text(
                    "select count(*) as n from positions where closed_at is null "
                    "and size_contracts <> 0 and not protected "
                    "and opened_at < :now - interval '30 seconds'"
                ),
                {"now": now},
            )
        ).one()
        beats: dict[str, datetime] | None = None
        if await self._exists("public.service_heartbeats"):
            beats = {
                r.service: r.beat_at
                for r in (
                    await c.execute(text("select service, beat_at from service_heartbeats"))
                ).all()
            }
        fidelity: list[dict[str, Any]] | None = None
        if await self._exists("public.fidelity_alerts"):
            fidelity = [
                {
                    "at": r.ts.isoformat(),
                    "kind": r.kind,
                    "symbol": r.symbol,
                    "diff_paise": int(r.diff_paise),
                }
                for r in (
                    await c.execute(
                        text(
                            "select ts, kind, symbol, diff_paise from fidelity_alerts "
                            "order by ts desc limit 20"
                        )
                    )
                ).all()
            ]
        # Held alerts are waiting by design; the daily summary is stored without a
        # push when quiet hours cover it. Neither is a queue problem.
        oldest = (
            await c.execute(
                text(
                    """
                    select min(a.created_at) as oldest_at from alerts a
                     where a.push_sent_at is null and not a.held
                       and a.kind <> 'daily_summary'
                       and a.created_at > :now - interval '1 hour'
                       and exists (select 1 from push_subscriptions s
                                    where s.user_id = a.user_id and s.fail_count < :dead)
                    """
                ),
                {"now": now, "dead": PUSH_DEAD_AFTER_FAILS},
            )
        ).one()
        failing = (
            await c.execute(
                text(
                    "select count(*) as n from push_subscriptions "
                    "where fail_count > 0 and fail_count < :dead"
                ),
                {"dead": PUSH_DEAD_AFTER_FAILS},
            )
        ).one()
        causes: int | None = None
        can = (
            await c.execute(
                text(
                    "select has_any_column_privilege(current_user, 'orders', 'select') and "
                    "has_any_column_privilege(current_user, 'order_transitions', 'select') as ok"
                )
            )
        ).one()
        if can.ok:
            causes = int(
                (
                    await c.execute(
                        text(
                            """
                            select count(*) as n from orders o
                             where o.role = 'entry' and o.trade_card_id is null
                               and not exists (
                                 select 1 from order_transitions t
                                  where t.order_id = o.id
                                    and t.cause in ('stop_button', 'stop', 'user_pressed_stop',
                                                    'forced_close', 'liquidation', 'forced'))
                            """
                        )
                    )
                )
                .one()
                .n
            )
        traders = (
            await c.execute(
                text(
                    """
                    select u.id, u.display_name,
                           (select max(e.ts) from events e where e.user_id = u.id) as last_active,
                           (select count(*) from positions p
                             where p.user_id = u.id and p.closed_at is null
                               and p.size_contracts <> 0) as open_positions,
                           (select count(*) from positions p
                             where p.user_id = u.id and p.closed_at is null
                               and p.size_contracts <> 0 and not p.protected) as unprotected
                      from users u where u.role = 'user' and u.status = 'active'
                     order by u.created_at
                    """
                )
            )
        ).all()
        return HealthInputs(
            unprotected_positions=int(unprotected.n),
            heartbeats=beats,
            fidelity_alerts=fidelity,
            oldest_waiting_alert_at=oldest.oldest_at,
            devices_failing=int(failing.n),
            causes_missing=causes,
            traders=[
                TraderHealth(
                    user_id=t.id,
                    name=t.display_name,
                    last_active=t.last_active,
                    open_positions=int(t.open_positions),
                    unprotected=int(t.unprotected),
                    missed_cards=None,  # missed_cards is Module 2's, not yet a table
                )
                for t in traders
            ],
        )

    async def ai_cost_rows(self, today: date, week_start: date) -> list[AiCostRow]:
        from fortitude_core.timeutil import trading_day_bounds

        t0, t1 = trading_day_bounds(today)
        w0, _ = trading_day_bounds(week_start)
        # Cost columns only; the grant would refuse anything the model wrote.
        rows = (
            await self.conn.execute(
                text(
                    """
                    select c.user_id, u.display_name as name, c.task,
                           coalesce(sum(c.cost_paise) filter (where c.ts >= :t0 and c.ts < :t1), 0)
                             as today_paise,
                           coalesce(sum(c.cost_paise) filter (where c.ts >= :w0 and c.ts < :t1), 0)
                             as week_paise,
                           coalesce(sum(c.cost_paise), 0) as total_paise,
                           count(*) as calls
                      from ai_calls c join users u on u.id = c.user_id
                     where c.user_id is not null
                     group by c.user_id, u.display_name, c.task
                    """
                ),
                {"t0": t0, "t1": t1, "w0": w0},
            )
        ).all()
        return [
            AiCostRow(
                user_id=r.user_id,
                name=r.name,
                task=r.task,
                today_paise=int(r.today_paise),
                week_paise=int(r.week_paise),
                total_paise=int(r.total_paise),
                calls=int(r.calls),
            )
            for r in rows
        ]

    async def active_trader_count(self, since: datetime, until: datetime) -> int:
        row = (await self.conn.execute(text(_ACTIVE_SQL), {"s": since, "e": until})).one()
        return int(row.n)

    async def bakeoff_rows(self, start: datetime, end: datetime) -> list[BakeoffRow]:
        rows = (await self.conn.execute(text(BAKEOFF_SQL), {"start": start, "end": end})).all()
        return [
            BakeoffRow(
                mode=r.mode,
                starting_point=r.starting_point,
                traders=int(r.traders),
                started=int(r.started),
                completed=int(r.completed),
                repeat_traders=int(r.repeat_traders),
                clarity_n=int(r.clarity_n),
                clarity_avg=r.clarity_avg,
                cards_shown=int(r.cards_shown),
                cards_expired=int(r.cards_expired),
                safety_incidents=int(r.safety_incidents),
                untagged_events=int(r.untagged_events),
                ai_cost_paise=int(r.ai_cost_paise),
                active_traders=int(r.active_traders),
                fix_hours=r.fix_hours,
            )
            for r in rows
        ]

    async def set_fix_hours(self, mode: str, hours: str, now: datetime) -> None:
        await self.conn.execute(
            text(
                """
                insert into bakeoff_fix_hours (mode, hours, updated_by, updated_at)
                values (:m, cast(:h as numeric), :by, :n)
                on conflict (mode) do update
                   set hours = excluded.hours, updated_by = excluded.updated_by,
                       updated_at = excluded.updated_at
                """
            ),
            {"m": mode, "h": hours, "by": self.admin_id, "n": now},
        )
