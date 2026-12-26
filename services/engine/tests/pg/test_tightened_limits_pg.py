"""A limit tightened from the limits screen holds at the very next risk check.

``PUT /v1/limits`` writes a new ``scope = 'account'`` version of ``risk_limits``
through ``fortitude_api.store_pg_limits.PgUserLimitsWrite``. This drives that
same write and then the real ``TradeService`` over the same rolled-back
transaction, so the engine has to read the new version at card build and again
at pre-send. Nothing is cached in between, and nothing needs a restart.

The write runs here as ``fortitude_system`` (the suite's role); the api runs it
as ``fortitude_app`` under forced RLS, which ``services/api/tests/pg`` covers.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

# The world (prices, book, funding, FX, heartbeat) is the trade-service suite's own.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pg_world import card, run

from fortitude_api.store_pg_limits import PgUserLimitsWrite
from fortitude_api.store_trader import RiskLimitRow
from fortitude_engine.testing import START

pytestmark = pytest.mark.db

STANDARD = RiskLimitRow(
    scope="account",
    budget_paise=2_500_000,
    per_trade_loss_bps=200,
    daily_loss_bps=500,
    total_loss_bps=1500,
    account_daily_loss_bps=800,
    max_leverage=Decimal(5),
    max_open_positions=3,
    max_trades_per_day=5,
    cooldown_after_stop_min=30,
    max_stopouts_per_day=2,
    signed_at=None,
)


class _Tx(PgUserLimitsWrite):
    def __init__(self, conn: AsyncConnection, user_id: UUID) -> None:
        self.conn = conn
        self.user_id = user_id


async def _tighten(conn: AsyncConnection, user_id: UUID, row: RiskLimitRow) -> int:
    tx = _Tx(conn, user_id)
    await tx.lock_account_limits()
    return await tx.insert_account_limits(row, now=START)


async def test_the_next_card_build_sizes_against_the_tighter_limit(
    conn: AsyncConnection,
    world: dict[str, Any],
) -> None:
    before = await card(world, risk_paise=50_000)
    assert before.allowed, before.block_message

    version = await _tighten(conn, world["user"], replace(STANDARD, per_trade_loss_bps=120))
    assert version == 1

    after = await card(world, risk_paise=50_000)
    assert not after.allowed
    assert "OVER_PER_TRADE_LIMIT" in after.block_codes
    assert after.block_message is not None and "₹300" in after.block_message
    inside = await card(world, risk_paise=30_000)
    assert inside.allowed, inside.block_message


async def test_placing_a_card_built_before_the_change_is_checked_against_the_new_one(
    conn: AsyncConnection,
    world: dict[str, Any],
) -> None:
    """The send path re-runs the checks on fresh context (card_build, then pre_send).

    A card built under the old limit and placed after the tighten is refused by
    the first of those, so it never reaches pre_send or the paper venue.
    """
    built = await card(world, risk_paise=50_000)
    assert built.allowed and built.card_id is not None

    await _tighten(conn, world["user"], replace(STANDARD, per_trade_loss_bps=120))

    placed = await world["svc"].place_order(world["user"], built.card_id)
    assert not placed.placed
    assert placed.block_message is not None and "₹300" in placed.block_message
    rows = await run(
        conn,
        "select phase, passed from risk_checks where trade_card_id = :c order by created_at",
        c=built.card_id,
    )
    assert [(r.phase, r.passed) for r in rows][-1] == ("card_build", False)
    assert "pre_send" not in {r.phase for r in rows}
    assert not await run(
        conn, "select 1 from orders where user_id = :u and role = 'entry'", u=world["user"]
    )


async def test_pre_send_reads_the_newest_version_too(
    conn: AsyncConnection,
    world: dict[str, Any],
) -> None:
    """With nothing changed, pre_send passes on the tighter version it reads itself."""
    await _tighten(conn, world["user"], replace(STANDARD, per_trade_loss_bps=120))
    built = await card(world, risk_paise=30_000)
    assert built.allowed and built.card_id is not None
    placed = await world["svc"].place_order(world["user"], built.card_id)
    assert placed.placed, placed.block_message
    rows = await run(
        conn,
        "select results from risk_checks where trade_card_id = :c and phase = 'pre_send'",
        c=built.card_id,
    )
    assert len(rows) == 1
    sizing = next(r for r in rows[0].results if r.get("number") == 2 or r.get("check") == 2)
    assert sizing["values"]["per_trade_limit_paise"] == "30000"


async def test_a_tighter_count_blocks_the_next_entry_and_versions_climb(
    conn: AsyncConnection,
    world: dict[str, Any],
) -> None:
    first = await card(world)
    assert (await world["svc"].place_order(world["user"], first.card_id)).placed

    assert await _tighten(conn, world["user"], replace(STANDARD, max_trades_per_day=2)) == 1
    assert (
        await _tighten(
            conn, world["user"], replace(STANDARD, max_trades_per_day=2, max_open_positions=1)
        )
        == 2
    )

    blocked = await card(world)
    assert not blocked.allowed
    assert "TOO_MANY_OPEN_POSITIONS" in blocked.block_codes
    latest = await run(
        conn,
        "select version, max_open_positions from risk_limits "
        "where user_id = :u and scope = 'account' order by version desc limit 1",
        u=world["user"],
    )
    assert (latest[0].version, latest[0].max_open_positions) == (2, 1)
