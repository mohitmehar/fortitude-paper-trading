"""The seeded trading world the trade-service database suites share.

``world`` is a fixture in ``pg/conftest.py``; these are the helpers around it.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_engine.testing import START, FakeClock
from fortitude_engine.trading.service import TradeHost, TradeService

D = Decimal


class OneConn:
    def __init__(self, conn: AsyncConnection) -> None:
        self.conn = conn

    @asynccontextmanager
    async def reader(self, user_id: UUID) -> AsyncIterator[AsyncConnection]:
        yield self.conn

    @asynccontextmanager
    async def writer(self) -> AsyncIterator[AsyncConnection]:
        yield self.conn


async def run(conn: AsyncConnection, sql: str, **p: Any) -> Any:
    result = await conn.execute(text(sql), p)
    return result.all() if result.returns_rows else []


async def build_world(conn: AsyncConnection, seed: dict[str, UUID]) -> dict[str, Any]:
    i, u = seed["instrument_id"], seed["user_id"]
    symbol = (await run(conn, "select symbol from instruments where id = :i", i=i))[0].symbol
    await run(
        conn, "insert into paper_accounts (user_id, starting_paise) values (:u, 2500000)", u=u
    )
    await run(
        conn,
        "insert into prices_latest (instrument_id, mark, best_bid, best_ask, ts) "
        "values (:i, 2000.25, 2000.00, 2000.50, :ts)",
        i=i,
        ts=START - timedelta(seconds=1),
    )
    bids = json.dumps([["2000.00", "200"], ["1999.50", "200"]])
    asks = json.dumps([["2000.50", "200"], ["2001.00", "200"]])
    await run(
        conn,
        "insert into orderbook_snapshots (instrument_id, ts, bids, asks, bid_levels, ask_levels) "
        "values (:i, :ts, cast(:b as jsonb), cast(:a as jsonb), 2, 2)",
        i=i,
        ts=START - timedelta(seconds=1),
        b=bids,
        a=asks,
    )
    await run(
        conn,
        "insert into funding_rates (instrument_id, ts, rate) values (:i, :ts, 0.0001)",
        i=i,
        ts=START - timedelta(hours=1),
    )
    await run(
        conn,
        "insert into fx_rates (pair, ts, rate, source) "
        "values ('USDINR', :ts, 84, 'reference_daily')",
        ts=START - timedelta(hours=2),
    )
    await run(
        conn,
        "insert into service_heartbeats (service, beat_at, detail) "
        "values (:s, :t, cast(:d as jsonb)) on conflict (service) do update "
        "set detail = excluded.detail, beat_at = excluded.beat_at",
        s=f"feed:{symbol}",
        t=START,
        d=json.dumps({"state": "fresh"}),
    )
    clock = FakeClock()
    svc = TradeService(OneConn(conn), env="testnet", clock=clock, host=TradeHost())
    return {"svc": svc, "clock": clock, "symbol": symbol, "user": u, "instr": i}


async def card(w: dict[str, Any], **kw: Any) -> Any:
    args: dict[str, Any] = {
        "symbol": w["symbol"],
        "side": "long",
        "stop": D("1990"),
        "risk_paise": 50_000,
        "leverage": 5,
    }
    args.update(kw)
    return await w["svc"].build_card(w["user"], **args)


def restarted(w: dict[str, Any], conn: AsyncConnection) -> TradeService:
    """A second process: same database, same clock, nothing in memory."""
    return TradeService(OneConn(conn), env="testnet", clock=w["clock"], host=TradeHost())


async def move_price(conn: AsyncConnection, w: dict[str, Any], price: str) -> None:
    """A new mark and a one-level book at it, stamped now."""
    now = w["clock"].now
    p = D(price)
    await run(
        conn,
        "update prices_latest set mark = :m, best_bid = :b, best_ask = :a, ts = :t "
        "where instrument_id = :i",
        m=p,
        b=p - D("0.5"),
        a=p,
        t=now,
        i=w["instr"],
    )
    await run(
        conn,
        "insert into orderbook_snapshots (instrument_id, ts, bids, asks, bid_levels, ask_levels) "
        "values (:i, :t, cast(:b as jsonb), cast(:a as jsonb), 1, 1)",
        i=w["instr"],
        t=now,
        b=json.dumps([[str(p - D("0.5")), "500"]]),
        a=json.dumps([[str(p), "500"]]),
    )
