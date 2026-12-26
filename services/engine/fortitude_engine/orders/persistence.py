"""Writing the engine's rows, each with its audit row, in one transaction.

Rule 6: "Every card, risk check, order change and STOP writes a row in the same
transaction as the change." The way that is made true here is that
:class:`PostgresJournal` is constructed **around a connection**, never around an
engine or a session factory. It cannot open a transaction of its own, so there
is no way to call it that writes the audit row separately from the change it
describes.

``fortitude_core.audit.write_audit`` is called directly, and nothing here
commits. The caller owns the transaction, which is the only place that knows
whether the whole change succeeded.

Everything ``docs/schema-requests/module-2.md`` asked for landed in 0021-0023,
so the three workarounds this module carried are gone: a fill's ``fx_rate`` and
``gst_paise`` are columns rather than audit inputs, a forced close is stored as
``liquidity = 'forced'`` rather than as a taker fill, and the paper wallet is
``paper_ledger`` and ``funding_charges`` rather than two lists inside the venue
process.

What is written here, and where each row's reader is:

===========================  =================================================
``orders``, ``brackets``     the order state machine's own rows
``order_transitions``        one per state change, with its audit row
``fills``                    one per fill, every figure in its own column
``positions``                the open position and, on close, the five columns
                             Module 6's net result reads (RECONCILE 6c)
``paper_ledger``             every signed paise movement; the balance is the sum
``funding_charges``          one per settlement, keyed against a double charge
``service_heartbeats``       the admin health panel's "last seen"
``fidelity_alerts``          where a paper figure differed from the venue's
``risk_checks``              both phases, with the full intent digest
``intent_receipts``          C1: his words and the card as it was on screen
``guard_state``              K2's cooldown and stop-out count
``kill_switches``            STOP
``alerts``                   N1: filled, stop or target hit, forced close
============================================================================
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.audit import Actor, Subject, payload_hash, write_audit
from fortitude_core.money import Paise
from fortitude_core.timeutil import in_quiet_hours, trading_day
from fortitude_engine.orders.engine import BracketRecord, OrderRecord
from fortitude_engine.orders.result import TradeResult
from fortitude_engine.paper.venue import FundingCharge, LedgerRow
from fortitude_engine.risk.types import RiskDecision

__all__ = ["ENV", "PostgresJournal"]

#: Everything is paper in this beta. `orders.env` is NOT NULL, so it is stated
#: rather than defaulted: a row that did not say which world it belonged to
#: would be the one row nobody could reason about if live ever returned.
ENV: Final = "paper"

_SYSTEM: Final = Actor(kind="system", id="engine")

_log = structlog.get_logger(__name__)


class PostgresJournal:
    """Row writers for one transaction. Satisfies ``AuditSink``.

    Construct it inside ``async with engine.begin() as conn:`` and throw it
    away when the block ends.
    """

    def __init__(self, conn: AsyncConnection, *, user_id: UUID) -> None:
        self.conn = conn
        self.user_id = user_id

    # ------------------------------------------------------------------
    # AuditSink
    # ------------------------------------------------------------------
    async def write(
        self,
        *,
        action: str,
        subject_kind: str,
        subject_id: str,
        inputs: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> None:
        await write_audit(
            self.conn,
            user_id=self.user_id,
            actor=_SYSTEM,
            action=action,  # type: ignore[arg-type]
            subject=Subject(kind=subject_kind, id=subject_id),
            inputs=dict(inputs),
            payload=dict(payload),
        )

    # ------------------------------------------------------------------
    # orders
    # ------------------------------------------------------------------
    async def upsert_order(self, record: OrderRecord) -> None:
        """Insert or update one ``orders`` row, keyed on the Fortitude id.

        The leverage ceiling and the mark-price trigger are CHECK constraints,
        so a bug in the engine fails here rather than reaching the venue. That
        is a second line, not the first: the risk engine and the paper venue
        both refuse above 5x before this is ever reached.
        """
        await self.conn.execute(
            text(
                """
                insert into orders
                  (user_id, trade_card_id, bracket_id, role, client_order_id,
                   venue_order_id, instrument_id, side, order_type, size_contracts,
                   filled_contracts, limit_price, stop_price, reduce_only, leverage,
                   margin_mode, state, state_reason, reprice_count, env, created_at, sent_at,
                   acked_at, last_synced_at)
                values
                  (:user_id, :trade_card_id, :bracket_id, :role, :client_order_id,
                   :venue_order_id, :instrument_id, :side, :order_type, :size_contracts,
                   :filled_contracts, :limit_price, :stop_price, :reduce_only, :leverage,
                   :margin_mode, :state, :state_reason, :reprice_count, :env,
                   coalesce(:created_at, now()), :sent_at, :acked_at, now())
                on conflict (client_order_id) do update set
                   venue_order_id   = excluded.venue_order_id,
                   filled_contracts = excluded.filled_contracts,
                   state            = excluded.state,
                   state_reason     = excluded.state_reason,
                   reprice_count    = excluded.reprice_count,
                   -- A trader's stop move amends the resting stop in place
                   -- (`OrderEngine.move_stop`), so the row has to follow it:
                   -- S25 reads the stop price from here.
                   stop_price       = excluded.stop_price,
                   -- Set once the brackets row exists; a null here would undo it
                   -- on the next sync, and `orders.bracket_id` is how S28 walks
                   -- a stop back to the entry it protects.
                   bracket_id       = coalesce(excluded.bracket_id, orders.bracket_id),
                   sent_at          = coalesce(orders.sent_at, excluded.sent_at),
                   acked_at         = coalesce(orders.acked_at, excluded.acked_at),
                   last_synced_at   = now()
                """
            ),
            {
                "user_id": self.user_id,
                "trade_card_id": record.trade_card_id,
                "bracket_id": record.bracket_id,
                "created_at": record.created_at,
                "role": record.role,
                "client_order_id": record.client_order_id,
                "venue_order_id": record.venue_order_id,
                "instrument_id": record.instrument_id,
                "side": record.side,
                "order_type": record.order_type,
                "size_contracts": record.size_contracts,
                "filled_contracts": record.filled_contracts,
                "limit_price": record.limit_price,
                "stop_price": record.stop_price,
                "reduce_only": record.reduce_only,
                "leverage": record.leverage,
                "margin_mode": record.margin_mode,
                "state": record.state,
                "state_reason": record.state_reason,
                "reprice_count": record.reprice_count,
                "env": ENV,
                "sent_at": record.sent_at,
                "acked_at": record.acked_at,
            },
        )

    async def insert_transition(
        self,
        record: OrderRecord,
        *,
        from_state: str | None,
        to_state: str,
        cause: str,
        at: datetime,
    ) -> None:
        """The ``order_transitions`` row on its own, with no audit row.

        What :class:`~fortitude_engine.orders.engine.OrderEngine` calls, because
        the engine writes its own audit row for every transition and has done
        since before this module existed — one sentence, one shape, whether or
        not a database is attached. In production the sink it writes that row
        through **is** this object, so both still go out on one connection
        inside one transaction (rule 6).
        """
        await self.conn.execute(
            text(
                """
                insert into order_transitions
                  (order_id, user_id, from_state, to_state, cause, at)
                select o.id, :user_id, :from_state, :to_state, :cause, :at
                  from orders o
                 where o.client_order_id = :client_order_id
                """
            ),
            {
                "user_id": self.user_id,
                "from_state": from_state,
                "to_state": to_state,
                "cause": cause,
                "at": at,
                "client_order_id": record.client_order_id,
            },
        )

    async def record_transition(
        self,
        record: OrderRecord,
        *,
        from_state: str | None,
        to_state: str,
        cause: str,
        at: datetime,
    ) -> None:
        """One ``order_transitions`` row plus its audit row, in this transaction.

        ``order_transitions.order_id`` is the uuid primary key, not the
        Fortitude id, so the insert looks it up rather than making the caller
        carry both.
        """
        await self.insert_transition(
            record, from_state=from_state, to_state=to_state, cause=cause, at=at
        )
        await self.write(
            action="order.transition",
            subject_kind="order",
            subject_id=record.client_order_id,
            inputs={
                "from": from_state,
                "to": to_state,
                "cause": cause,
                "filled": record.filled_contracts,
            },
            payload={"order": record.client_order_id, "state": to_state},
        )

    async def upsert_bracket(self, bracket: BracketRecord) -> None:
        await self.conn.execute(
            text(
                """
                insert into brackets
                  (id, user_id, entry_order_id, stop_order_id, target_order_id,
                   status, stop_qty, stop_confirmed_at, stop_replaced_count)
                select
                  :id, :user_id, entry.id, stop.id, target.id,
                  :status, :stop_qty, :stop_confirmed_at, :stop_replaced_count
                  from orders entry
                  left join orders stop on stop.client_order_id = :stop_cid
                  left join orders target on target.client_order_id = :target_cid
                 where entry.client_order_id = :entry_cid
                on conflict (id) do update set
                  stop_order_id       = excluded.stop_order_id,
                  target_order_id     = excluded.target_order_id,
                  status              = excluded.status,
                  stop_qty            = excluded.stop_qty,
                  stop_confirmed_at   = excluded.stop_confirmed_at,
                  stop_replaced_count = excluded.stop_replaced_count
                """
            ),
            {
                "id": bracket.id,
                "user_id": self.user_id,
                "entry_cid": bracket.entry_client_order_id,
                "stop_cid": bracket.stop_client_order_id,
                "target_cid": bracket.target_client_order_id,
                "status": bracket.status,
                "stop_qty": bracket.stop_qty,
                "stop_confirmed_at": bracket.stop_confirmed_at,
                "stop_replaced_count": bracket.stop_replaced_count,
            },
        )

    # ------------------------------------------------------------------
    # risk and receipts
    # ------------------------------------------------------------------
    async def record_risk_checks(
        self,
        *,
        trade_card_id: UUID,
        decision: RiskDecision,
        context_snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        """``risk_checks`` plus audit (rule 5 and rule 6).

        ``written_by`` is filled by the database from ``current_user``, which is
        the one claim the application cannot forge: a restrictive policy lets
        only ``fortitude_system`` insert a ``pre_send`` row, and the order
        engine trusts nothing else.
        """
        await self.conn.execute(
            text(
                """
                insert into risk_checks
                  (user_id, trade_card_id, phase, passed, results, intent_digest,
                   context_snapshot, engine_version)
                values
                  (:user_id, :trade_card_id, :phase, :passed, cast(:results as jsonb),
                   :intent_digest, cast(:context_snapshot as jsonb), :engine_version)
                """
            ),
            {
                "user_id": self.user_id,
                "trade_card_id": trade_card_id,
                "phase": decision.phase,
                "passed": decision.passed,
                "results": _json(decision.as_json()),
                "intent_digest": decision.intent_digest,
                "context_snapshot": _json(dict(context_snapshot or {})),
                "engine_version": decision.engine_version,
            },
        )
        await self.write(
            action="risk.checked",
            subject_kind="trade_card",
            subject_id=str(trade_card_id),
            inputs={
                "phase": decision.phase,
                "passed": decision.passed,
                "codes": list(decision.codes),
                # 16 hex characters, not 64. `fortitude_core.logging.find_secret`
                # treats any opaque run of 32 or more as a secret and
                # `write_audit` refuses rather than redacts, so a full digest
                # cannot go in an audit row. The whole digest is in
                # `risk_checks.intent_digest`; this is enough to join on.
                "intent_digest_16": decision.intent_digest.hex()[:16],
                "engine_version": decision.engine_version,
            },
            payload={"results": decision.as_json()},
        )

    async def record_intent_receipt(
        self,
        *,
        trade_card_id: UUID,
        card_snapshot: Mapping[str, Any],
        user_words: str | None,
        approval_kind: Literal["tap", "mandate"],
        approval_ref: UUID | None,
        order_ids: Sequence[UUID],
    ) -> None:
        """C1: his words, the card as it was on screen, and what approved it.

        The snapshot is stored rather than joined, because the card can be
        re-priced afterwards and the receipt must not change with it.
        """
        await self.conn.execute(
            text(
                """
                insert into intent_receipts
                  (user_id, trade_card_id, user_words, card_snapshot, card_hash,
                   approval_kind, approval_ref, order_ids)
                values
                  (:user_id, :trade_card_id, :user_words, cast(:card_snapshot as jsonb),
                   :card_hash, :approval_kind, :approval_ref, :order_ids)
                """
            ),
            {
                "user_id": self.user_id,
                "trade_card_id": trade_card_id,
                "user_words": user_words,
                "card_snapshot": _json(dict(card_snapshot)),
                "card_hash": payload_hash(dict(card_snapshot)),
                "approval_kind": approval_kind,
                "approval_ref": approval_ref,
                "order_ids": list(order_ids),
            },
        )
        await self.write(
            action="card.approved",
            subject_kind="trade_card",
            subject_id=str(trade_card_id),
            inputs={"approval_kind": approval_kind, "orders": [str(o) for o in order_ids]},
            payload={"card": dict(card_snapshot)},
        )

    # ------------------------------------------------------------------
    # guards and STOP
    # ------------------------------------------------------------------
    async def record_stopout(self, *, instrument_id: UUID, at: datetime, counts: int) -> None:
        """Add a stop-out to the trading day's count and start the cooldown (K2)."""
        await self.conn.execute(
            text(
                """
                insert into guard_state
                  (user_id, instrument_id, trading_day, last_stop_at, stopouts_today)
                values (:user_id, :instrument_id, :trading_day, :at, :counts)
                on conflict (user_id, instrument_id, trading_day) do update set
                  last_stop_at   = greatest(guard_state.last_stop_at, excluded.last_stop_at),
                  stopouts_today = guard_state.stopouts_today + excluded.stopouts_today
                """
            ),
            {
                "user_id": self.user_id,
                "instrument_id": instrument_id,
                "trading_day": trading_day(at),
                "at": at,
                "counts": counts,
            },
        )

    async def engage_kill_switch(
        self,
        *,
        scope: Literal["global", "user", "strategy_run", "agent"],
        scope_id: UUID | None,
        reason: str,
        at: datetime,
    ) -> None:
        """One ``kill_switches`` row and its audit row, in this transaction."""
        await self.conn.execute(
            text(
                """
                insert into kill_switches
                  (scope, user_id, scope_id, engaged, reason, engaged_by, engaged_at)
                values
                  (:scope, :user_id, :scope_id, true, :reason, 'engine', :at)
                """
            ),
            {
                "scope": scope,
                "user_id": None if scope == "global" else self.user_id,
                "scope_id": scope_id,
                "reason": reason,
                "at": at,
            },
        )
        await self.write(
            action="kill.engaged",
            subject_kind=scope,
            subject_id=str(scope_id or self.user_id),
            inputs={"scope": scope, "reason": reason},
            payload={"scope": scope},
        )

    async def release_kill_switch(
        self,
        *,
        scope: Literal["global", "user", "strategy_run", "agent"],
        scope_id: UUID | None,
        at: datetime,
    ) -> None:
        await self.conn.execute(
            text(
                """
                update kill_switches
                   set engaged = false, released_at = :at, released_by = 'engine'
                 where scope = :scope
                   and coalesce(scope_id, '00000000-0000-0000-0000-000000000000')
                       = coalesce(:scope_id, '00000000-0000-0000-0000-000000000000')
                   and engaged
                """
            ),
            {"scope": scope, "scope_id": scope_id, "at": at},
        )
        await self.write(
            action="kill.released",
            subject_kind=scope,
            subject_id=str(scope_id or self.user_id),
            inputs={"scope": scope},
            payload={"scope": scope},
        )

    # ------------------------------------------------------------------
    # fills
    # ------------------------------------------------------------------
    async def record_fill(
        self,
        *,
        client_order_id: str,
        venue_fill_id: str,
        price: Any,
        size_contracts: int,
        fee_usd: Any,
        fee_paise: Paise,
        gst_paise: Paise,
        liquidity: str,
        fx_rate: Any,
        ts: datetime,
    ) -> None:
        """One ``fills`` row, with every figure in a column of its own.

        0022 added ``fx_rate`` and ``gst_paise`` and widened the ``liquidity``
        CHECK to allow ``forced`` — the three items at the top of
        ``docs/schema-requests/module-2.md``. So a rupee figure now recomputes
        from the row, and "how many forced closes has he had" is a query against
        ``fills`` rather than a walk of the audit log.

        ``fx_rate`` is nullable in the column and never null here: a fill
        without one is a rupee figure that cannot be reproduced.
        """
        if fx_rate is None:
            raise ValueError(
                f"fill {venue_fill_id} has no fx_rate; the column is nullable only "
                "so that fills seeded before 0022 stay valid, and a new fill "
                "without one is a rupee figure nobody can recompute"
            )
        await self.conn.execute(
            text(
                """
                insert into fills
                  (user_id, order_id, venue_fill_id, price, size_contracts,
                   fee_usd, fee_paise, gst_paise, liquidity, fx_rate, env, ts)
                select :user_id, o.id, :venue_fill_id, :price, :size_contracts,
                       :fee_usd, :fee_paise, :gst_paise, :liquidity, :fx_rate,
                       :env, :ts
                  from orders o
                 where o.client_order_id = :client_order_id
                on conflict (venue_fill_id) do nothing
                """
            ),
            {
                "user_id": self.user_id,
                "venue_fill_id": venue_fill_id,
                "price": price,
                "size_contracts": size_contracts,
                "fee_usd": fee_usd,
                "fee_paise": int(fee_paise),
                "gst_paise": int(gst_paise),
                "liquidity": liquidity,
                "fx_rate": fx_rate,
                "env": ENV,
                "ts": ts,
                "client_order_id": client_order_id,
            },
        )
        await self.write(
            action="order.transition",
            subject_kind="fill",
            subject_id=venue_fill_id,
            inputs={
                "order": client_order_id,
                "price": str(price),
                "size": size_contracts,
                "liquidity": liquidity,
                "fx_rate": str(fx_rate),
                "gst_paise": int(gst_paise),
                "fee_paise": int(fee_paise),
            },
            payload={"fill": venue_fill_id},
        )

    # ------------------------------------------------------------------
    # positions: the row Module 6's net result reads (RECONCILE 6c)
    # ------------------------------------------------------------------
    async def upsert_position(self, result: TradeResult) -> None:
        """The open position, with what it has cost so far.

        ``positions_one_open_per_instrument`` is a **partial** unique index —
        ``where closed_at is null`` — so the conflict target carries the same
        predicate. That is what makes this an upsert over the open row while
        leaving every closed row for the same instrument alone: a trader who
        trades gold twice a day has one open row and a history, not a row that
        gets overwritten.
        """
        await self.conn.execute(
            text(
                """
                insert into positions
                  (user_id, instrument_id, env, owner_kind, owner_id,
                   size_contracts, avg_entry, protected, protecting_bracket_id,
                   is_foreign, realised_paise, fees_paise, gst_paise,
                   funding_paise, peak_contracts, margin_mode, opened_at, last_reconciled_at)
                values
                  (:user_id, :instrument_id, :env, :owner_kind, :owner_id,
                   :size_contracts, :avg_entry, :protected, :bracket_id,
                   :is_foreign, :realised_paise, :fees_paise, :gst_paise,
                   :funding_paise, :peak_contracts, :margin_mode, :opened_at, now())
                on conflict (user_id, env, instrument_id) where closed_at is null
                do update set
                   owner_kind            = excluded.owner_kind,
                   owner_id              = excluded.owner_id,
                   size_contracts        = excluded.size_contracts,
                   avg_entry             = excluded.avg_entry,
                   protected             = excluded.protected,
                   protecting_bracket_id = excluded.protecting_bracket_id,
                   is_foreign            = excluded.is_foreign,
                   realised_paise        = excluded.realised_paise,
                   fees_paise            = excluded.fees_paise,
                   gst_paise             = excluded.gst_paise,
                   funding_paise         = excluded.funding_paise,
                   peak_contracts        = greatest(
                       coalesce(positions.peak_contracts, 0), excluded.peak_contracts
                   ),
                   last_reconciled_at    = now()
                """
            ),
            self._position_params(result),
        )

    async def close_position(self, result: TradeResult) -> None:
        """Close the open row and write the five columns Module 6 reads.

        RECONCILE item 6c: ``exit_price``, ``fees_paise``, ``gst_paise``,
        ``funding_paise`` and ``exit_reason`` had no writer, so the daily summary
        and the trades CSV showed gross. ``net = realised - fees - gst -
        funding``, and all three cost columns are CHECKed positive, which
        :class:`~fortitude_engine.orders.result.TradeResult` guarantees.

        ``size_contracts`` goes to zero in the same statement as ``closed_at``,
        so the partial unique index never sees two open rows for one instrument,
        and the audit row goes out on this connection (rule 6).
        """
        if result.exit_reason is None or result.closed_at is None:
            raise ValueError(
                f"position on {result.instrument_id} has no exit reason or time; "
                "a closed position with neither is a row the trades export cannot "
                "explain, so it is refused rather than written half-finished"
            )
        await self.conn.execute(
            text(
                """
                update positions
                   set size_contracts     = 0,
                       avg_entry          = :avg_entry,
                       protected          = false,
                       realised_paise     = :realised_paise,
                       fees_paise         = :fees_paise,
                       gst_paise          = :gst_paise,
                       funding_paise      = :funding_paise,
                       peak_contracts     = greatest(
                           coalesce(peak_contracts, 0), :peak_contracts
                       ),
                       exit_price         = :exit_price,
                       exit_reason        = :exit_reason,
                       closed_at          = :closed_at,
                       last_reconciled_at = now()
                 where user_id = :user_id
                   and instrument_id = :instrument_id
                   and env = :env
                   and closed_at is null
                """
            ),
            {
                **self._position_params(result),
                "exit_price": result.exit_price,
                "exit_reason": result.exit_reason,
                "closed_at": result.closed_at,
            },
        )
        await self.write(
            action="position.closed",
            subject_kind="position",
            subject_id=str(result.instrument_id),
            inputs={
                "exit_reason": result.exit_reason,
                "exit_price": str(result.exit_price),
                "realised_paise": int(result.realised_paise),
                "fees_paise": int(result.fees_paise),
                "gst_paise": int(result.gst_paise),
                "funding_paise": int(result.funding_paise),
                "net_paise": int(result.net_paise),
                "peak_contracts": result.peak_contracts,
            },
            payload={"instrument": str(result.instrument_id)},
        )

    def _position_params(self, result: TradeResult) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "instrument_id": result.instrument_id,
            "env": ENV,
            "owner_kind": result.owner_kind,
            "owner_id": result.owner_id,
            "size_contracts": result.size_contracts,
            "avg_entry": result.avg_entry,
            "protected": result.protected,
            "bracket_id": result.protecting_bracket_id,
            "is_foreign": result.is_foreign,
            "realised_paise": int(result.realised_paise),
            "fees_paise": int(result.fees_paise),
            "gst_paise": int(result.gst_paise),
            "funding_paise": int(result.funding_paise),
            "peak_contracts": result.peak_contracts,
            "margin_mode": result.margin_mode,
            "opened_at": result.opened_at,
        }

    # ------------------------------------------------------------------
    # the paper wallet (0022)
    # ------------------------------------------------------------------
    async def append_ledger(self, rows: Sequence[LedgerRow]) -> int:
        """Every signed paise movement the venue has made that is not stored yet.

        0022's ``paper_ledger`` is cash only — ``deposit``, ``fee``, ``gst``,
        ``pnl``, ``funding``, ``reset`` — and locked margin is derived from the
        open positions and the live orders, so "the ledger sum equals the
        reported balance" holds by construction rather than by reconciliation.
        The table is append-only by trigger, so this inserts and never updates.

        Returns how many rows were written. The caller is expected to keep a
        cursor; a venue restarted from the database replays its own ledger.
        """
        if not rows:
            return 0
        await self.conn.execute(
            text(
                """
                insert into paper_ledger
                  (user_id, kind, amount_paise, at, client_order_id, venue_fill_id)
                values
                  (:user_id, :kind, :amount_paise, :at, :client_order_id, :venue_fill_id)
                """
            ),
            [
                {
                    "user_id": self.user_id,
                    "kind": row.kind,
                    "amount_paise": int(row.amount_paise),
                    "at": row.at,
                    "client_order_id": row.client_order_id,
                    "venue_fill_id": row.venue_fill_id,
                }
                for row in rows
            ],
        )
        return len(rows)

    async def record_funding_charges(self, charges: Sequence[FundingCharge]) -> None:
        """One row per settlement, keyed so a replay cannot charge him twice.

        ``unique (user_id, instrument_id, interval_end)`` plus ``do nothing`` is
        the whole guarantee: a restart that re-settles an interval is a no-op
        rather than a second charge, which is the failure the table exists to
        make impossible.
        """
        if not charges:
            return
        await self.conn.execute(
            text(
                """
                insert into funding_charges
                  (user_id, instrument_id, interval_end, rate, notional_usd, amount_paise)
                values
                  (:user_id, :instrument_id, :interval_end, :rate, :notional_usd,
                   :amount_paise)
                on conflict (user_id, instrument_id, interval_end) do nothing
                """
            ),
            [
                {
                    "user_id": self.user_id,
                    "instrument_id": charge.instrument_id,
                    "interval_end": charge.interval_end,
                    "rate": charge.rate,
                    "notional_usd": charge.notional_usd,
                    "amount_paise": int(charge.amount_paise),
                }
                for charge in charges
            ],
        )

    # ------------------------------------------------------------------
    # admin health (RECONCILE 6c, second half)
    # ------------------------------------------------------------------
    async def beat(
        self,
        service: str,
        *,
        at: datetime,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        """One ``service_heartbeats`` row, upserted.

        The admin health panel shows "unknown" for every service until
        something writes these. ``service`` is the name the panel reads —
        ``engine``, ``reconciler``, ``feed:<symbol>``, ``worker``, ``push`` — and
        the table is keyed on it, so a beat is an upsert and the table stays one
        row per service rather than a log.

        No audit row: a heartbeat is not a state change, and rule 6's "every
        state change writes a row" would become noise at one row every few
        seconds per service.
        """
        await self.conn.execute(
            text(
                """
                insert into service_heartbeats (service, beat_at, detail)
                values (:service, :at, cast(:detail as jsonb))
                on conflict (service) do update set
                  beat_at = excluded.beat_at,
                  detail  = excluded.detail
                """
            ),
            {"service": service, "at": at, "detail": _json(dict(detail or {}))},
        )

    # ------------------------------------------------------------------
    # alerts (N1, N2)
    # ------------------------------------------------------------------
    async def raise_alert(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        deep_link: str | None,
        dedupe_key: str,
        payload: Mapping[str, Any],
        critical: bool,
        ignores_quiet_hours: bool,
        at: datetime,
    ) -> UUID | None:
        """One ``alerts`` row and its ``alert.raised`` audit row, on this connection.

        The engine's half of the api's ``fortitude_api.alerts.raise_alert``,
        with the same row shape, the same dedupe key in ``payload`` and the same
        quiet-hours rule (``fortitude_core.timeutil.in_quiet_hours``): an alert
        that arrives inside his window is stored ``held``, so the centre shows
        it at once and the 07:00 sweep releases it. A critical alert, or a kind
        that ignores quiet hours (a stop or target hit), is never held.

        The engine has no push sender, so ``push_sent_at`` stays null here.
        Returns None when the dedupe key is already stored: the stream and the
        ten-second reconcile can both see the same fill after a restart.

        Inside a savepoint, and a failure is logged and swallowed: the alert
        rides in the fill's transaction, and an alert that could not be written
        must never roll back the stop fill it was about (rule 11).
        """
        try:
            async with self.conn.begin_nested():
                return await self._insert_alert(
                    kind=kind,
                    title=title,
                    body=body,
                    deep_link=deep_link,
                    dedupe_key=dedupe_key,
                    payload=payload,
                    critical=critical,
                    ignores_quiet_hours=ignores_quiet_hours,
                    at=at,
                )
        except SQLAlchemyError as exc:
            _log.warning("alert.raise_failed", kind=kind, error=type(exc).__name__)
            return None

    async def _insert_alert(
        self,
        *,
        kind: str,
        title: str,
        body: str,
        deep_link: str | None,
        dedupe_key: str,
        payload: Mapping[str, Any],
        critical: bool,
        ignores_quiet_hours: bool,
        at: datetime,
    ) -> UUID | None:
        exists = (
            await self.conn.execute(
                text(
                    "select 1 from alerts where user_id = :u "
                    "and payload ->> 'dedupe_key' = :k limit 1"
                ),
                {"u": self.user_id, "k": dedupe_key},
            )
        ).first()
        if exists is not None:
            return None
        ignores = critical or ignores_quiet_hours
        prefs = (
            await self.conn.execute(
                text("select quiet_start, quiet_end from user_preferences where user_id = :u"),
                {"u": self.user_id},
            )
        ).first()
        held = (
            not ignores
            and prefs is not None
            and prefs.quiet_start is not None
            and prefs.quiet_end is not None
            and in_quiet_hours(at, prefs.quiet_start, prefs.quiet_end)
        )
        stored = {**dict(payload), "dedupe_key": dedupe_key}
        alert_id: UUID = (
            await self.conn.execute(
                text(
                    """
                    insert into alerts
                      (user_id, kind, severity, ignores_quiet_hours, title, body,
                       deep_link, payload, held, created_at)
                    values
                      (:u, :kind, :sev, :iq, :title, :body, :link,
                       cast(:payload as jsonb), :held, :at)
                    returning id
                    """
                ),
                {
                    "u": self.user_id,
                    "kind": kind,
                    "sev": "critical" if critical else "normal",
                    "iq": ignores,
                    "title": title,
                    "body": body,
                    "link": deep_link,
                    "payload": _json(stored),
                    "held": held,
                    "at": at,
                },
            )
        ).scalar_one()
        await self.write(
            action="alert.raised",
            subject_kind="alert",
            subject_id=str(alert_id),
            inputs={"alert_id": str(alert_id), "kind": kind, "held": held},
            payload={"alert_id": str(alert_id), "kind": kind},
        )
        return alert_id

    async def record_fidelity_alert(
        self,
        *,
        kind: Literal["fill", "fee", "funding"],
        symbol: str | None,
        diff_paise: Paise,
        detail: str = "",
        at: datetime | None = None,
    ) -> None:
        """Where the paper venue's own figure disagreed with the venue's.

        Append-only by trigger: it is the evidence that paper fidelity is being
        measured at all, and a fidelity log that can be tidied measures nothing.
        ``diff_paise`` is signed — which way the paper figure was wrong matters,
        because flattering and punishing a trader are different bugs.
        """
        await self.conn.execute(
            text(
                """
                insert into fidelity_alerts (ts, kind, symbol, diff_paise, detail)
                values (coalesce(:at, now()), :kind, :symbol, :diff_paise, :detail)
                """
            ),
            {
                "at": at,
                "kind": kind,
                "symbol": symbol,
                "diff_paise": int(diff_paise),
                "detail": detail,
            },
        )


def _json(value: Any) -> str:
    """Canonical JSON, with the same rules ``canonical_payload`` uses.

    Sorted keys, no insignificant whitespace, and ``default=str`` so a Decimal
    serialises as its exact digits rather than raising — a float is the one
    thing that never reaches here (R10). It takes a list as well as a mapping,
    which ``canonical_payload`` does not, because ``risk_checks.results`` is an
    array of verdicts.
    """
    import json

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
