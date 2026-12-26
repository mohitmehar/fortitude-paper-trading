"""Persist a plain-words rule's backtest (Module 8, S21), so a return visit has something to show.

Writes ``backtests`` (``metrics``, ``robustness``) and ``backtest_trades`` in one
transaction, in the shape ``docs/schema-requests/module-6.md`` section A item 3
says the api reads:

* ``metrics = {"total": CaseBlock, "cases": [CaseBlock, ...], "source_tag": str}``
  where a ``CaseBlock`` is ``dataclasses.asdict`` of the rules package's block
  (``avg_hold_days`` as a string);
* ``robustness = gate_json(GateResult)``.

**Rule 7.** ``fortitude_system``'s policies are ``using (true)``, so every query
here names the user: the version is read ``where id = :v and user_id = :u``, and
every inserted row carries the same ``user_id``. A version that is not his reads
as absent, which is not an error worth distinguishing.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.lab.gate import GateResult
from fortitude_worker.lab.models import BacktestResult, Trade
from fortitude_worker.pg.desk import _default, gate_json


@dataclass(frozen=True, slots=True)
class VersionRow:
    id: UUID
    user_id: UUID
    strategy_id: UUID
    version: int
    spec: dict[str, Any]
    risk_per_case: dict[str, int]
    assumptions_confirmed: bool


def case_json(block: Any) -> dict[str, Any]:
    """A ``CaseBlock`` (any dataclass of the same fields) as plain JSON: Decimals as strings."""
    out: dict[str, Any] = json.loads(json.dumps(asdict(block), default=_default))
    return out


def rule_metrics(report: Any) -> dict[str, Any]:
    return {
        "total": case_json(report.total),
        "cases": [case_json(c) for c in report.cases],
        "source_tag": report.source_tag,
    }


_INSERT_TRADE = text(
    """
    insert into backtest_trades
      (backtest_id, user_id, entry_ts, exit_ts, side, entry_px, exit_px, size,
       fees_usd, funding_usd, pnl_usd, pnl_paise, case_id, contracts, leverage,
       gst_usd, slippage_usd, fees_paise, gst_paise, funding_paise, slippage_paise,
       worst_paise, exit_reason, funding_estimated)
    values
      (cast(:bt as uuid), cast(:u as uuid), :entry_ts, :exit_ts, :side, :entry_px, :exit_px,
       :contracts, :fees_usd, :funding_usd, :pnl_usd, :pnl_paise, :case_id, :contracts,
       :leverage, :gst_usd, :slippage_usd, :fees_paise, :gst_paise, :funding_paise,
       :slippage_paise, :worst_paise, :exit_reason, :funding_estimated)
    """
)


def _trade_row(t: Trade, bt: str, user: str) -> dict[str, Any]:
    return {
        "bt": bt,
        "u": user,
        "entry_ts": t.entry_ts,
        "exit_ts": t.exit_ts,
        "side": t.side,
        "entry_px": t.entry_px,
        "exit_px": t.exit_px,
        "contracts": t.contracts,
        "fees_usd": t.fees_usd,
        "funding_usd": t.funding_usd,
        "pnl_usd": t.pnl_usd,
        "pnl_paise": int(t.pnl_paise),
        "case_id": t.case_id,
        "leverage": t.leverage,
        "gst_usd": t.gst_usd,
        "slippage_usd": t.slippage_usd,
        "fees_paise": int(t.fees_paise),
        "gst_paise": int(t.gst_paise),
        "funding_paise": int(t.funding_paise),
        "slippage_paise": int(t.slippage_paise),
        "worst_paise": min(0, int(t.worst_paise)),
        "exit_reason": t.exit_reason,
        "funding_estimated": t.funding_estimated,
    }


class PgRuleBacktestStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def version(self, user_id: UUID, version_id: UUID) -> VersionRow | None:
        async with as_system(self._engine) as conn:
            r = (
                await conn.execute(
                    text(
                        "select id, user_id, strategy_id, version, spec, risk_per_case, "
                        "assumptions_confirmed from strategy_versions "
                        "where id = :v and user_id = :u"
                    ),
                    {"v": version_id, "u": user_id},
                )
            ).first()
        if r is None:
            return None
        return VersionRow(
            r.id,
            r.user_id,
            r.strategy_id,
            r.version,
            r.spec,
            {str(k): int(v) for k, v in (r.risk_per_case or {}).items()},
            bool(r.assumptions_confirmed),
        )

    async def save(
        self,
        *,
        user_id: UUID,
        version_id: UUID,
        report: Any,
        base: BacktestResult,
        trades: Sequence[Trade],
        gate: GateResult,
        spec_hash_hex: str,
        started_at: datetime,
        finished_at: datetime,
    ) -> UUID:
        """One ``backtests`` row (status ``done``) and its trades. Returns the backtest id."""
        async with as_system(self._engine) as conn:
            bt = (
                await conn.execute(
                    text(
                        "insert into backtests (user_id, strategy_version_id, data_from, data_to, "
                        "engine_version, cost_profile, status, metrics, robustness, started_at, "
                        "finished_at, data_hash, indicator_version, skipped_signals, spec_hash, "
                        "seed) values (:u, :v, :df, :dt, :ev, cast(:cp as jsonb), 'done', "
                        "cast(:m as jsonb), cast(:r as jsonb), :st, :fin, :dh, :iv, :sk, "
                        "decode(:sh, 'hex'), :seed) returning id"
                    ),
                    {
                        "u": user_id,
                        "v": version_id,
                        "df": report.data_from,
                        "dt": report.data_to,
                        "ev": report.engine_version,
                        "cp": json.dumps(base.cost_profile.as_json()),
                        "m": json.dumps(rule_metrics(report)),
                        "r": json.dumps(gate_json(gate)),
                        "st": started_at,
                        "fin": finished_at,
                        "dh": report.data_hash,
                        "iv": base.indicator_version,
                        "sk": report.skipped_signals,
                        "sh": spec_hash_hex,
                        "seed": gate.seed,
                    },
                )
            ).scalar_one()
            if trades:
                await conn.execute(
                    _INSERT_TRADE, [_trade_row(t, str(bt), str(user_id)) for t in trades]
                )
        return UUID(str(bt))
