"""Does the database have what a sink needs? Ask it; never create it.

Several sinks are written against tables and columns that live in migrations
0021 and later (``docs/schema-requests/module-5.md`` and ``-7.md``). A job that
needs one calls :func:`require` first. If anything is missing it raises
``JobSkipped`` with the names of what is missing, so the job is recorded as
skipped, not failed and retried, and starts working the day the migration lands
with no code change.

This module only reads the catalogue (``pg_attribute``, ``has_table_privilege``).
No code in the worker applies DDL.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.runner import JobSkipped

__all__ = ["CAPABILITIES", "Need", "missing", "require"]


@dataclass(frozen=True, slots=True)
class Need:
    """A table, optional columns it must have, and privileges the system role must hold."""

    table: str
    columns: tuple[str, ...] = ()
    privileges: tuple[str, ...] = ("select",)


CAPABILITIES: Final[Mapping[str, tuple[Need, ...]]] = {
    # Module 5, schema request items 1, 5, 6 (migration 0025).
    "news": (
        Need("news_items", ("domain", "screen_status", "lang"), ("select", "insert", "update")),
        Need("news_fetch_state", ("instrument", "last_success_at"), ("select", "insert", "update")),
        Need("screen_log", ("verdict", "reason_code", "layer"), ("insert",)),
    ),
    "filings": (Need("filings", ("accession", "filed_at"), ("select", "insert", "update")),),
    "macro": (
        Need("macro_series", (), ("select", "insert", "update")),
        Need("macro_observations", (), ("select", "insert", "update")),
    ),
    # Module 7, schema request item 5 (migration 0026).
    "scan": (
        Need("market_observations", ("metric", "source_url"), ("select", "insert")),
        Need("strategy_ideas", ("source_url", "state"), ("select", "insert")),
    ),
    # Module 7, schema requests 1 and 2 (migration 0026).
    "desk": (
        Need(
            "strategy_catalogue",
            ("status", "gate_status", "gate_checked_at", "gate_result", "beta_unchecked"),
            ("select", "update"),
        ),
        Need("strategy_listing_events", ("from_status", "to_status", "reason"), ("insert",)),
        Need("audit_events", ("action", "subject_kind"), ("insert",)),
    ),
    # Switched-on strategies and rules (ADR 0015): migration 0042.
    "strategy_signals": (
        Need("strategy_run_state", ("last_bar_ts", "armed"), ("select", "insert", "update")),
        Need("strategy_signals", ("bar_ts", "status"), ("select", "insert", "update")),
    ),
    # Module 8's rule backtests (S21): migrations 0026 and 0027.
    "rule_backtest": (
        Need("strategy_versions", ("risk_per_case", "assumptions_confirmed"), ("select",)),
        Need("backtests", ("data_hash", "spec_hash", "seed"), ("select", "insert")),
        Need("backtest_trades", ("case_id", "worst_paise"), ("insert",)),
    ),
}

_PROBE = text(
    """
    select to_regclass(:qualified) is not null as present,
           coalesce((select array_agg(a.attname::text)
                       from pg_attribute a
                      where a.attrelid = to_regclass(:qualified)
                        and a.attnum > 0 and not a.attisdropped), '{}') as cols,
           coalesce(bool_and(has_table_privilege(current_user, to_regclass(:qualified),
                                                 p.priv)), false) as privs
      from unnest(cast(:privs as text[])) as p(priv)
    """
)


async def missing(engine: AsyncEngine, capability: str) -> list[str]:
    """Human-readable gaps for ``capability``; empty means ready."""
    gaps: list[str] = []
    async with as_system(engine) as conn:
        for need in CAPABILITIES[capability]:
            row = (
                await conn.execute(
                    _PROBE,
                    {
                        "qualified": f"public.{need.table}",
                        "privs": list(need.privileges),
                    },
                )
            ).one()
            if not row.present:
                gaps.append(f"table {need.table}")
                continue
            absent = [c for c in need.columns if c not in row.cols]
            if absent:
                gaps.append(f"{need.table}.{'/'.join(absent)}")
            if not row.privs:
                gaps.append(f"{need.table} privilege {'/'.join(need.privileges)}")
    return gaps


async def require(engine: AsyncEngine, capability: str) -> None:
    """Raise ``JobSkipped`` naming what the schema lacks. Returns when ready."""
    gaps = await missing(engine, capability)
    if gaps:
        raise JobSkipped(f"waiting on the schema ({capability}): missing " + ", ".join(gaps))
