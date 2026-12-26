"""The trader screens' SQL, for the Postgres store.

Mixed into ``_PgUser``. Runs as ``fortitude_app`` under forced RLS, and every
query on a user table names ``user_id`` as well, so the scope does not rest on
the policy alone. Nothing here selects ``ai_calls.output``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_api.store_trader import (
    ActivityRow,
    AgentRow,
    BacktestRow,
    CatalogueRow,
    EventCardRow,
    GuardRow,
    InstrumentRef,
    MandateRow,
    NewAgent,
    NewRuleVersion,
    NewRun,
    RiskLimitRow,
    RuleRow,
    RuleSummaryRow,
    RuleVersionRow,
    RunLimits,
    RunRow,
    RunSignal,
    UsageToday,
)

__all__ = ["PgUserTrader"]

#: One of his strategy or rule runs: what it last checked and decided, the entry
#: waiting for him, and whether a trade of its own is open.
_RUN_SELECT: Final = """
select r.id, not (r.status in ('running', 'paused')
                  and (r.expires_at is null or r.expires_at > now())) as ended,
       case when r.catalogue_id is not null then 'strategy' else 'rules' end as kind,
       coalesce(cat.name, st.name, 'Strategy') as name, i.display_name as instrument,
       r.approval_mode, r.live_trades_confirmed, r.started_at, r.status, r.pause_reason,
       r.expires_at, coalesce(cat.spec, sv.spec) ->> 'timeframe' as timeframe,
       rs.checked_at, rs.problem, to_jsonb(latest) as latest, to_jsonb(waiting) as waiting
  from strategy_runs r
  join instruments i on i.id = r.instrument_id
  left join strategy_catalogue cat on cat.id = r.catalogue_id
  left join strategy_versions sv on sv.id = r.strategy_version_id
  left join strategies st on st.id = sv.strategy_id
  left join strategy_run_state rs on rs.run_id = r.id
  left join lateral (
    select id, kind, side, status, note, decided_at, wait_until from strategy_signals
     where run_id = r.id order by decided_at desc, (kind = 'entry') desc limit 1) latest on true
  left join lateral (
    select id, kind, side, status, note, decided_at, wait_until from strategy_signals
     where run_id = r.id and status = 'waiting' and wait_until > now()
     order by decided_at desc limit 1) waiting on true
 where r.user_id = :u
"""
_IS_ON: Final = """
   and r.status in ('running', 'paused') and (r.expires_at is null or r.expires_at > now())
"""
#: The runs that are on. One that has reached its end date is over.
_RUNS: Final = _RUN_SELECT + _IS_ON
#: Those, and any that ended with its trade still open: it closes that trade by its exit rule.
_OR_HOLDING: Final = """
   and ((r.status in ('running', 'paused') and (r.expires_at is null or r.expires_at > now()))
        or exists (select 1 from positions p
                    where p.user_id = r.user_id and p.owner_kind = 'strategy_run'
                      and p.owner_id = r.id and p.closed_at is null and p.size_contracts <> 0))
 order by r.started_at
"""
_RUNS_SHOWN: Final = _RUN_SELECT + _OR_HOLDING


def _signal(doc: Mapping[str, Any] | None) -> RunSignal | None:
    if doc is None:
        return None
    until = doc["wait_until"]
    return RunSignal(
        id=UUID(doc["id"]),
        kind=doc["kind"],
        side=doc["side"],
        status=doc["status"],
        note=doc["note"],
        decided_at=datetime.fromisoformat(doc["decided_at"]),
        wait_until=None if until is None else datetime.fromisoformat(until),
    )


def _run_row(r: Any) -> RunRow:
    return RunRow(
        id=r.id,
        kind=r.kind,
        name=r.name,
        instrument=r.instrument,
        approval=r.approval_mode,
        confirmed_trades=r.live_trades_confirmed,
        started_at=r.started_at,
        status=r.status,
        pause_reason=r.pause_reason,
        paused_until=None,
        expires_at=r.expires_at,
        timeframe=r.timeframe or "1d",
        checked_at=r.checked_at,
        problem=r.problem,
        last_signal=_signal(r.latest),
        waiting=_signal(r.waiting),
        ended=r.ended,
    )


_CAT_COLS = (
    "id, slug, version, name, one_liner, spec, status, gate_status, gate_checked_at, "
    "gate_result, backtest_summary, paper_started_at, source_url, source_idea, beta_unchecked"
)


def _cat(r: Any) -> CatalogueRow:
    return CatalogueRow(
        id=r.id,
        slug=r.slug,
        version=r.version,
        name=r.name,
        one_liner=r.one_liner,
        spec=r.spec,
        status=r.status,
        gate_status=r.gate_status,
        gate_checked_at=r.gate_checked_at,
        gate_result=r.gate_result,
        backtest_summary=r.backtest_summary or {},
        paper_started_at=r.paper_started_at,
        beta_unchecked=bool(r.beta_unchecked),
        source_url=r.source_url,
        source_idea=r.source_idea,
    )


def _jsonb(value: Any) -> str:
    return json.dumps(value, default=str)


_INSERT_LIMITS = """
insert into risk_limits
  (id, user_id, scope, scope_id, version, budget_paise, per_trade_loss_bps, daily_loss_bps,
   total_loss_bps, max_leverage, max_open_positions, max_trades_per_day, expires_at, signed_at)
values
  (:id, :u, :scope, :scope_id,
   (select coalesce(max(version), 0) + 1 from risk_limits
     where user_id = :u and scope = :scope and scope_id = :scope_id),
   :budget, :per_trade, :daily, :total, :lev, :open, :trades,
   :exp, :now)
"""


class PgUserTrader:
    conn: AsyncConnection
    user_id: UUID

    async def _all(self, sql: str, params: Mapping[str, Any] | None = None) -> list[Any]:
        return list((await self.conn.execute(text(sql), dict(params or {}))).all())

    async def _first(self, sql: str, params: Mapping[str, Any] | None = None) -> Any:
        return (await self.conn.execute(text(sql), dict(params or {}))).first()

    # --- marketplace ---------------------------------------------------------
    async def catalogue_latest(self) -> list[CatalogueRow]:
        rows = await self._all(
            f"select distinct on (slug) {_CAT_COLS} from strategy_catalogue "  # noqa: S608
            "order by slug, version desc"
        )
        return [_cat(r) for r in rows]

    async def catalogue_get(self, slug: str) -> CatalogueRow | None:
        row = await self._first(
            f"select {_CAT_COLS} from strategy_catalogue where slug = :s "  # noqa: S608
            "order by version desc limit 1",
            {"s": slug},
        )
        return None if row is None else _cat(row)

    async def instrument_by_symbol(self, symbol: str) -> InstrumentRef | None:
        row = await self._first(
            "select id, symbol, display_name from instruments where symbol = :s "
            "order by (env = 'live') desc limit 1",
            {"s": symbol},
        )
        return None if row is None else InstrumentRef(row.id, row.symbol, row.display_name)

    async def instrument_owner(self, instrument_id: UUID) -> str | None:
        row = await self._first(
            "select owner_kind from instrument_owners "
            "where user_id = :u and env = 'paper' and instrument_id = :i",
            {"u": self.user_id, "i": instrument_id},
        )
        return None if row is None else str(row.owner_kind)

    async def run_on_instrument(self, instrument_id: UUID) -> bool:
        row = await self._first(
            "select exists (select 1 from strategy_runs where user_id = :u "
            "and instrument_id = :i and status in ('running', 'paused') "
            "and (expires_at is null or expires_at > now())) as e",
            {"u": self.user_id, "i": instrument_id},
        )
        return bool(row.e)

    async def _insert_limits(
        self,
        *,
        limits_id: UUID,
        scope: str,
        scope_id: UUID,
        limits: RunLimits,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        await self.conn.execute(
            text(_INSERT_LIMITS),
            {
                "id": limits_id,
                "u": self.user_id,
                "scope": scope,
                "scope_id": scope_id,
                "budget": limits.budget_paise,
                "per_trade": limits.per_trade_loss_bps,
                "daily": limits.daily_loss_bps,
                "total": limits.total_loss_bps,
                "lev": limits.max_leverage,
                "open": limits.max_open_positions,
                "trades": limits.max_trades_per_day,
                "exp": expires_at,
                "now": now,
            },
        )

    async def create_strategy_run(
        self,
        *,
        catalogue_id: UUID,
        instrument_id: UUID,
        limits: RunLimits,
        approval_mode: str,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewRun:
        run_id, limits_id, mandate_id = uuid4(), uuid4(), uuid4()
        await self._insert_limits(
            limits_id=limits_id,
            scope="strategy_run",
            scope_id=run_id,
            limits=limits,
            now=now,
            expires_at=expires_at,
        )
        await self.conn.execute(
            text(
                """
                insert into strategy_runs
                  (id, user_id, catalogue_id, instrument_id, mode, approval_mode,
                   risk_limits_id, started_at, expires_at)
                values (:id, :u, :c, :i, 'paper', :a, :l, :now, :exp)
                """
            ),
            {
                "id": run_id,
                "u": self.user_id,
                "c": catalogue_id,
                "i": instrument_id,
                "a": approval_mode,
                "l": limits_id,
                "now": now,
                "exp": expires_at,
            },
        )
        await self.conn.execute(
            text(
                """
                insert into mandates
                  (id, user_id, strategy_run_id, version, body, status, signed_at,
                   signed_via, expires_at)
                values (:id, :u, :r, 1, cast(:b as jsonb), 'signed', :now, 'app_tap', :exp)
                """
            ),
            {
                "id": mandate_id,
                "u": self.user_id,
                "r": run_id,
                "b": _jsonb(mandate_body),
                "now": now,
                "exp": expires_at,
            },
        )
        return NewRun(run_id, limits_id, mandate_id)

    # --- rules ---------------------------------------------------------------
    async def rule_list(self) -> list[RuleSummaryRow]:
        """His own rules, newest first, each with its newest version's gate result.

        Two lateral joins rather than two more round trips per rule: the newest
        version, and the newest finished backtest of that version. ``origin <>
        'catalogue'`` keeps a marketplace run he switched on out of the list -
        that is S17's, not his own writing - and ``archived_at is null`` keeps a
        rule he put away out of it.
        """
        rows = await self._all(
            """
            select s.id, s.name, s.origin, s.created_at,
                   v.id as version_id, v.version, v.spec,
                   exists (select 1 from strategy_runs r
                            where r.strategy_version_id = v.id and r.user_id = :u
                              and r.status in ('running', 'paused')
                              and (r.expires_at is null or r.expires_at > now())) as running,
                   b.robustness
              from strategies s
              join lateral (
                    select id, version, spec from strategy_versions
                     where strategy_id = s.id and user_id = :u
                     order by version desc limit 1
                   ) v on true
              left join lateral (
                    select robustness from backtests
                     where strategy_version_id = v.id and user_id = :u and status = 'done'
                     order by finished_at desc nulls last, created_at desc limit 1
                   ) b on true
             where s.user_id = :u and s.origin <> 'catalogue' and s.archived_at is null
             order by s.created_at desc
            """,
            {"u": self.user_id},
        )
        return [
            RuleSummaryRow(
                id=r.id,
                name=r.name,
                origin=r.origin,
                created_at=r.created_at,
                version=r.version,
                version_id=r.version_id,
                spec=r.spec,
                running=bool(r.running),
                robustness=r.robustness or {},
            )
            for r in rows
        ]

    async def rule_name_taken(self, name: str) -> bool:
        row = await self._first(
            "select exists (select 1 from strategies "
            "where user_id = :u and name = :n and archived_at is null) as e",
            {"u": self.user_id, "n": name},
        )
        return bool(row.e)

    async def rule_save_version(
        self,
        *,
        strategy_id: UUID,
        name: str,
        origin: str,
        version: int,
        spec: Mapping[str, Any],
        risk_per_case: Mapping[str, int],
        readback: Mapping[str, Any],
        diff: Sequence[Mapping[str, Any]] | None,
        spec_hash: str,
        created_by: str,
        session_id: str,
        user_words: Sequence[str],
        now: datetime,
    ) -> NewRuleVersion:
        if version == 1:
            await self.conn.execute(
                text(
                    """
                    insert into strategies (id, user_id, name, origin, created_at)
                    values (:id, :u, :n, :o, :now)
                    """
                ),
                {"id": strategy_id, "u": self.user_id, "n": name, "o": origin, "now": now},
            )
        version_id = uuid4()
        await self.conn.execute(
            text(
                """
                insert into strategy_versions
                  (id, strategy_id, user_id, version, spec, spec_hash, readback, diff,
                   risk_per_case, assumptions_confirmed, created_by, created_at)
                values
                  (:id, :s, :u, :v, cast(:spec as jsonb), :hash, cast(:readback as jsonb),
                   cast(:diff as jsonb), cast(:risk as jsonb), true, :by, :now)
                """
            ),
            {
                "id": version_id,
                "s": strategy_id,
                "u": self.user_id,
                "v": version,
                "spec": _jsonb(spec),
                # `spec_hash` is bytea: fortitude_rules hands back hex (0027).
                "hash": bytes.fromhex(spec_hash),
                "readback": _jsonb(readback),
                "diff": None if diff is None else _jsonb([dict(d) for d in diff]),
                "risk": _jsonb(dict(risk_per_case)),
                "by": created_by,
                "now": now,
            },
        )
        # His words and the validated spec; never a model reply (rule 3, 0027).
        await self.conn.execute(
            text(
                """
                insert into rule_drafts
                  (user_id, session_id, user_words, spec, status, turns, created_at, updated_at)
                values (:u, :sid, cast(:words as text[]), cast(:spec as jsonb),
                        'confirmed', :turns, :now, :now)
                """
            ),
            {
                "u": self.user_id,
                "sid": session_id,
                "words": list(user_words),
                "spec": _jsonb(spec),
                "turns": len(user_words),
                "now": now,
            },
        )
        return NewRuleVersion(strategy_id, version_id, version)

    async def rule_run(self, rule_id: UUID) -> RunRow | None:
        row = await self._first(
            _RUNS + " and st.id = :i order by r.started_at desc limit 1",
            {"u": self.user_id, "i": rule_id},
        )
        return None if row is None else _run_row(row)

    async def create_rule_run(
        self,
        *,
        strategy_version_id: UUID,
        instrument_id: UUID,
        limits: RunLimits,
        approval_mode: str,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewRun:
        run_id, limits_id, mandate_id = uuid4(), uuid4(), uuid4()
        await self._insert_limits(
            limits_id=limits_id,
            scope="strategy_run",
            scope_id=run_id,
            limits=limits,
            now=now,
            expires_at=expires_at,
        )
        await self.conn.execute(
            text(
                """
                insert into strategy_runs
                  (id, user_id, strategy_version_id, instrument_id, mode, approval_mode,
                   risk_limits_id, started_at, expires_at)
                values (:id, :u, :v, :i, 'paper', :a, :l, :now, :exp)
                """
            ),
            {
                "id": run_id,
                "u": self.user_id,
                "v": strategy_version_id,
                "i": instrument_id,
                "a": approval_mode,
                "l": limits_id,
                "now": now,
                "exp": expires_at,
            },
        )
        await self.conn.execute(
            text(
                """
                insert into mandates
                  (id, user_id, strategy_run_id, version, body, status, signed_at,
                   signed_via, expires_at)
                values (:id, :u, :r, 1, cast(:b as jsonb), 'signed', :now, 'app_tap', :exp)
                """
            ),
            {
                "id": mandate_id,
                "u": self.user_id,
                "r": run_id,
                "b": _jsonb(mandate_body),
                "now": now,
                "exp": expires_at,
            },
        )
        return NewRun(run_id, limits_id, mandate_id)

    async def set_run_status(self, run_id: UUID, *, status: str, reason: str | None) -> bool:
        """Only from ``running`` or ``paused``: a run that ended is switched on afresh."""
        result = await self.conn.execute(
            text(
                """
                update strategy_runs set status = :s, pause_reason = :reason
                 where id = :id and user_id = :u and status in ('running', 'paused')
                """
            ),
            {"id": run_id, "u": self.user_id, "s": status, "reason": reason},
        )
        if result.rowcount and status == "stopped":
            # STOP may have paused it. It is not one of the things to start again.
            await self.conn.execute(
                text(
                    """
                    update stop_receipts set halted = (
                      select coalesce(jsonb_agg(h), '[]'::jsonb) from jsonb_array_elements(halted) h
                       where h ->> 'id' <> :id)
                     where user_id = :u and released_at is null
                    """
                ),
                {"id": str(run_id), "u": self.user_id},
            )
        return bool(result.rowcount)

    async def run_get(self, run_id: UUID) -> RunRow | None:
        row = await self._first(_RUNS + " and r.id = :id", {"u": self.user_id, "id": run_id})
        return None if row is None else _run_row(row)

    async def enqueue_rule_backtest(self, *, version_id: UUID, dedupe_key: str) -> bool:
        """``fortitude_app`` holds INSERT on ``jobs`` and nothing else (0013).

        It cannot read the queue, so ``dedupe_key`` is the whole of the guard
        against a double tap: the second ask for the same key collides with the
        unique index and this answers ``False``, which the screen reads as
        "already asked for".

        **Nothing here may read the table, and two obvious spellings do.** This
        role has no SELECT on ``jobs`` on purpose, and the database suite caught
        both attempts in turn:

        * ``returning id`` - Postgres needs SELECT on every column named in a
          RETURNING clause;
        * ``on conflict (dedupe_key) do nothing`` - inferring the arbiter index
          reads that column, so it needs SELECT as well.

        Both are "permission denied for table jobs" however correct they look,
        and the in-memory store cannot tell you, because it has no grants. So
        the collision is simply allowed to happen: a plain INSERT needs only
        INSERT, a unique violation is enforcement rather than reading, and the
        SAVEPOINT keeps the surrounding transaction - and the audit row on it -
        usable after the rollback.
        """
        try:
            async with self.conn.begin_nested():
                await self.conn.execute(
                    text(
                        """
                        insert into jobs
                          (queue, kind, payload, user_id, dedupe_key, max_attempts)
                        values ('backtest', 'rule_backtest', cast(:p as jsonb), :u, :k, 2)
                        """
                    ),
                    {
                        "p": _jsonb({"version_id": str(version_id)}),
                        "u": self.user_id,
                        "k": dedupe_key,
                    },
                )
        except IntegrityError:
            return False
        return True

    async def rule_get(self, rule_id: UUID) -> RuleRow | None:
        row = await self._first(
            "select id, name, origin, created_at from strategies "
            "where id = :i and user_id = :u and origin <> 'catalogue'",
            {"i": rule_id, "u": self.user_id},
        )
        return None if row is None else RuleRow(row.id, row.name, row.origin, row.created_at)

    async def rule_versions(self, rule_id: UUID) -> list[RuleVersionRow]:
        rows = await self._all(
            """
            select v.id, v.version, v.spec, v.risk_per_case, v.diff, v.created_by, v.created_at,
                   exists (select 1 from strategy_runs r
                            where r.strategy_version_id = v.id and r.user_id = :u
                              and r.status in ('running', 'paused')
                              and (r.expires_at is null or r.expires_at > now())) as running
              from strategy_versions v
             where v.strategy_id = :i and v.user_id = :u
             order by v.version desc
            """,
            {"i": rule_id, "u": self.user_id},
        )
        return [
            RuleVersionRow(
                id=r.id,
                version=r.version,
                spec=r.spec,
                risk_per_case=r.risk_per_case or {},
                diff=r.diff,
                created_by=r.created_by,
                created_at=r.created_at,
                running=bool(r.running),
            )
            for r in rows
        ]

    async def rule_backtest(self, version_id: UUID) -> BacktestRow | None:
        row = await self._first(
            """
            select id, strategy_version_id, metrics, robustness, data_from, data_to,
                   finished_at, skipped_signals, engine_version
              from backtests
             where strategy_version_id = :v and user_id = :u and status = 'done'
             order by finished_at desc nulls last, created_at desc limit 1
            """,
            {"v": version_id, "u": self.user_id},
        )
        if row is None:
            return None
        return BacktestRow(
            id=row.id,
            strategy_version_id=row.strategy_version_id,
            metrics=row.metrics or {},
            robustness=row.robustness or {},
            data_from=row.data_from,
            data_to=row.data_to,
            finished_at=row.finished_at,
            skipped_signals=row.skipped_signals,
            engine_version=row.engine_version,
        )

    # --- limits --------------------------------------------------------------
    async def account_limits(self) -> RiskLimitRow | None:
        r = await self._first(
            """
            select scope, budget_paise, per_trade_loss_bps, daily_loss_bps, total_loss_bps,
                   account_daily_loss_bps, max_leverage, max_open_positions,
                   max_trades_per_day, cooldown_after_stop_min, max_stopouts_per_day, signed_at
              from risk_limits
             where user_id = :u and scope = 'account'
             order by version desc limit 1
            """,
            {"u": self.user_id},
        )
        if r is None:
            return None
        return RiskLimitRow(
            scope=r.scope,
            budget_paise=int(r.budget_paise),
            per_trade_loss_bps=r.per_trade_loss_bps,
            daily_loss_bps=r.daily_loss_bps,
            total_loss_bps=r.total_loss_bps,
            account_daily_loss_bps=r.account_daily_loss_bps,
            max_leverage=r.max_leverage,
            max_open_positions=r.max_open_positions,
            max_trades_per_day=r.max_trades_per_day,
            cooldown_after_stop_min=r.cooldown_after_stop_min,
            max_stopouts_per_day=r.max_stopouts_per_day,
            signed_at=r.signed_at,
        )

    async def guard_rows(self, day: date) -> list[GuardRow]:
        rows = await self._all(
            """
            select i.display_name as instrument, g.last_stop_at, g.stopouts_today
              from guard_state g join instruments i on i.id = g.instrument_id
             where g.user_id = :u and g.trading_day = :d and g.stopouts_today > 0
             order by i.display_name
            """,
            {"u": self.user_id, "d": day},
        )
        return [GuardRow(r.instrument, r.last_stop_at, r.stopouts_today) for r in rows]

    async def run_rows(self) -> list[RunRow]:
        runs = await self._all(_RUNS_SHOWN, {"u": self.user_id})
        out = [_run_row(r) for r in runs]
        agents = await self._all(
            """
            select id, approval_state, paper_started_at, status, pause_reason, paused_until
              from agents
             where user_id = :u and status not in ('stopped', 'expired', 'draft')
             order by created_at
            """,
            {"u": self.user_id},
        )
        out += [
            RunRow(
                id=a.id,
                kind="agent",
                name="Thesis agent",
                instrument="Your chosen instruments",
                approval=a.approval_state,
                confirmed_trades=0,
                started_at=a.paper_started_at,
                status=a.status,
                pause_reason=a.pause_reason,
                paused_until=a.paused_until,
            )
            for a in agents
        ]
        return out

    async def missed_cards(self) -> Mapping[UUID, int]:
        rows = await self._all(
            """
            select owner_id, count(*) as n from trade_cards
             where user_id = :u and status = 'expired' and approved_at is null
               and owner_id is not null and owner_kind <> 'strategy_run'
             group by owner_id
            union all
            -- A run asks with a signal, and a card exists only once he opens it.
            select run_id, count(*) from strategy_signals
             where user_id = :u and status = 'expired'
             group by run_id
            """,
            {"u": self.user_id},
        )
        return {r.owner_id: int(r.n) for r in rows}

    async def usage_today(self, day_start: datetime) -> UsageToday:
        # The same five reads as the engine's risk context
        # (fortitude_engine.trading.service._context), so a meter here and a
        # block there can never disagree about what today has used.
        r = await self._first(
            """
            select
              (select coalesce(sum(realised_paise), 0) from positions
                where user_id = :u and closed_at >= :d and owner_kind = 'manual') as mine,
              (select coalesce(sum(realised_paise), 0) from positions
                where user_id = :u and closed_at >= :d) as everyone,
              (select coalesce(sum(realised_paise), 0) from positions
                where user_id = :u and closed_at is not null
                  and opened_at > coalesce((select max(at) from paper_ledger
                    where user_id = :u and kind = 'reset'), '-infinity')) as total,
              (select count(*) from positions
                where user_id = :u and closed_at is null and size_contracts <> 0) as open_n,
              (select count(*) from orders
                where user_id = :u and role = 'entry' and created_at >= :d
                  and state in ('sent', 'partly_filled', 'filled', 'protected')) as entries
            """,
            {"u": self.user_id, "d": day_start},
        )
        if r is None:
            return UsageToday()
        return UsageToday(
            realised_today_paise=int(r.mine or 0),
            account_realised_today_paise=int(r.everyone or 0),
            realised_total_paise=int(r.total or 0),
            open_positions=int(r.open_n or 0),
            entries_today=int(r.entries or 0),
        )

    async def user_kill_engaged(self) -> bool:
        row = await self._first(
            "select exists (select 1 from kill_switches "
            "where scope = 'user' and user_id = :u and engaged) as e",
            {"u": self.user_id},
        )
        return bool(row.e)

    # --- agent ---------------------------------------------------------------
    async def agent_current(self) -> AgentRow | None:
        a = await self._first(
            """
            select id, status, event_types, instruments, paused_until, pause_reason,
                   paper_started_at, current_mandate_id
              from agents
             where user_id = :u and status not in ('stopped', 'expired')
             order by created_at desc limit 1
            """,
            {"u": self.user_id},
        )
        if a is None:
            return None
        mandate = None
        if a.current_mandate_id is not None:
            m = await self._first(
                "select id, version, body, status, signed_at, expires_at from mandates "
                "where id = :i and user_id = :u",
                {"i": a.current_mandate_id, "u": self.user_id},
            )
            if m is not None:
                mandate = MandateRow(m.id, m.version, m.body, m.status, m.signed_at, m.expires_at)
        return AgentRow(
            id=a.id,
            status=a.status,
            event_types=list(a.event_types or []),
            instruments=list(a.instruments or []),
            paused_until=a.paused_until,
            pause_reason=a.pause_reason,
            paper_started_at=a.paper_started_at,
            mandate=mandate,
        )

    async def sign_agent_mandate(
        self,
        *,
        event_types: Sequence[str],
        instruments: Sequence[str],
        limits: RunLimits,
        mandate_body: Mapping[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> NewAgent:
        existing = await self._first(
            "select id, current_mandate_id from agents where user_id = :u "
            "and status not in ('stopped', 'expired') order by created_at desc limit 1 "
            "for update",
            {"u": self.user_id},
        )
        mandate_id, limits_id = uuid4(), uuid4()
        if existing is None:
            agent_id = uuid4()
            version = 1
            await self.conn.execute(
                text(
                    "insert into agents (id, user_id, status, event_types, instruments, "
                    "approval_state) values (:id, :u, 'draft', :e, :i, 'confirm_each')"
                ),
                {"id": agent_id, "u": self.user_id, "e": list(event_types), "i": list(instruments)},
            )
            superseded = None
        else:
            agent_id = existing.id
            superseded = existing.current_mandate_id
            top = await self._first(
                "select coalesce(max(version), 0) as v from mandates "
                "where agent_id = :a and user_id = :u",
                {"a": agent_id, "u": self.user_id},
            )
            version = int(top.v) + 1
        await self._insert_limits(
            limits_id=limits_id,
            scope="agent",
            scope_id=agent_id,
            limits=limits,
            now=now,
            expires_at=expires_at,
        )
        await self.conn.execute(
            text(
                """
                insert into mandates
                  (id, user_id, agent_id, version, body, status, signed_at, signed_via,
                   supersedes_id, expires_at)
                values (:id, :u, :a, :v, cast(:b as jsonb), 'signed', :now, 'app_tap',
                        :sup, :exp)
                """
            ),
            {
                "id": mandate_id,
                "u": self.user_id,
                "a": agent_id,
                "v": version,
                "b": _jsonb(mandate_body),
                "now": now,
                "sup": superseded,
                "exp": expires_at,
            },
        )
        # The old mandate is not touched: ``mandates_signed_has_a_time_and_a_channel`` ties
        # status 'signed' to its signature fields, so 'superseded' would mean erasing the
        # record of what he signed. ``agents.current_mandate_id`` and ``supersedes_id`` say
        # which one is in force (docs/schema-requests/module-6.md).
        await self.conn.execute(
            text(
                "update agents set current_mandate_id = :m, event_types = :e, instruments = :i, "
                "status = case when status = 'draft' then 'paper' else status end "
                "where id = :a and user_id = :u"
            ),
            {
                "m": mandate_id,
                "e": list(event_types),
                "i": list(instruments),
                "a": agent_id,
                "u": self.user_id,
            },
        )
        return NewAgent(agent_id, limits_id, mandate_id, version)

    async def next_event(
        self, kinds: Sequence[str], instruments: Sequence[str], now: datetime
    ) -> tuple[str, datetime] | None:
        row = await self._first(
            """
            select title, ts from calendar_events
             where ts > :now and upper(kind) = any(:k) and instruments && :i
             order by ts limit 1
            """,
            {"now": now, "k": [k.upper() for k in kinds], "i": list(instruments)},
        )
        return None if row is None else (str(row.title), row.ts)

    async def event_card_for(self, event_id: UUID) -> EventCardRow | None:
        r = await self._first(
            """
            select ec.id, ec.agent_run_id, ec.event_id, ec.outcomes, ec.position_impacts,
                   ec.history, ec.created_at, ce.ts as event_ts, ce.kind as event_kind,
                   ce.title as event_title,
                   tc.id as card_id, tc.side as card_side, tc.status as card_status,
                   ci.display_name as card_instrument, tc.body as card_body,
                   tc.invalidation as card_invalidation, tc.max_loss_paise,
                   tc.target_gain_paise, tc.funding_per_day_paise, tc.expires_at as card_expires
              from event_cards ec
              join calendar_events ce on ce.id = ec.event_id
              left join lateral (
                    select a.trade_card_id from agent_actions a
                     where a.agent_run_id = ec.agent_run_id and a.user_id = :u
                       and a.kind = 'proposed' and a.trade_card_id is not null
                     order by a.created_at limit 1) pa on true
              left join trade_cards tc on tc.id = pa.trade_card_id and tc.user_id = :u
              left join instruments ci on ci.id = tc.instrument_id
             where ec.user_id = :u and (ec.id = :i or ec.event_id = :i)
             order by ec.created_at desc limit 1
            """,
            {"u": self.user_id, "i": event_id},
        )
        if r is None:
            return None
        return EventCardRow(
            id=r.id,
            agent_run_id=r.agent_run_id,
            event_id=r.event_id,
            outcomes=r.outcomes or [],
            position_impacts=r.position_impacts or [],
            history=r.history or {},
            created_at=r.created_at,
            event_ts=r.event_ts,
            event_kind=r.event_kind,
            event_title=r.event_title,
            card_id=r.card_id,
            card_side=r.card_side,
            card_status=r.card_status,
            card_instrument=r.card_instrument,
            card_body=r.card_body or {},
            card_invalidation=r.card_invalidation,
            card_max_loss_paise=None if r.max_loss_paise is None else int(r.max_loss_paise),
            card_target_gain_paise=(
                None if r.target_gain_paise is None else int(r.target_gain_paise)
            ),
            card_funding_per_day_paise=(
                None if r.funding_per_day_paise is None else int(r.funding_per_day_paise)
            ),
            card_expires_at=r.card_expires,
        )

    async def agent_activity(self, limit: int) -> list[ActivityRow]:
        # reason_text is read for noop and rejected rows only: those sentences are
        # built by code in the agent. A proposed row's text is the model's "wrong if"
        # line, so it is not selected at all.
        rows = await self._all(
            """
            select a.id, a.kind, a.reason_code,
                   case when a.kind in ('noop', 'rejected') then a.reason_text end as reason_text,
                   a.created_at, a.trade_card_id, tc.side as card_side,
                   ci.display_name as card_instrument
              from agent_actions a
              left join trade_cards tc on tc.id = a.trade_card_id and tc.user_id = :u
              left join instruments ci on ci.id = tc.instrument_id
             where a.user_id = :u
             order by a.created_at desc limit :n
            """,
            {"u": self.user_id, "n": limit},
        )
        return [
            ActivityRow(
                id=r.id,
                kind=r.kind,
                reason_code=r.reason_code,
                reason_text=r.reason_text,
                created_at=r.created_at,
                trade_card_id=r.trade_card_id,
                card_side=r.card_side,
                card_instrument=r.card_instrument,
            )
            for r in rows
        ]

    async def recent_event_cards(self, limit: int) -> list[tuple[UUID, str, datetime]]:
        rows = await self._all(
            "select ec.event_id, ce.title, ec.created_at from event_cards ec "
            "join calendar_events ce on ce.id = ec.event_id "
            "where ec.user_id = :u order by ec.created_at desc limit :n",
            {"u": self.user_id, "n": limit},
        )
        return [(r.event_id, str(r.title), r.created_at) for r in rows]

    # --- habit profile ---------------------------------------------------------
    async def habit_counts(self) -> Mapping[str, int]:
        rows = await self._all(
            "select pattern, count(*) as n from trade_pattern_tags "
            "where user_id = :u and cleared_at is null group by pattern",
            {"u": self.user_id},
        )
        return {r.pattern: int(r.n) for r in rows}

    async def clear_habit_profile(self, now: datetime) -> Mapping[str, int]:
        rows = await self._all(
            "update trade_pattern_tags set cleared_at = :now "
            "where user_id = :u and cleared_at is null returning pattern",
            {"u": self.user_id, "now": now},
        )
        counts: dict[str, int] = {}
        for r in rows:
            counts[r.pattern] = counts.get(r.pattern, 0) + 1
        return counts
