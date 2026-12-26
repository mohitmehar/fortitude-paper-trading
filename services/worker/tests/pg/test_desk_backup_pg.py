"""The desk's backup-history read (ADR 0009) against the migrated schema.

Three things a fake store cannot prove: the desk's own-history query never picks up a
backup series that is linked to the same instrument and longer; ``backup_inputs`` joins
the two by returns; and a backup series whose symbol changes (gold: XAUTUSDT to
PAXGUSDT) replaces the old one as the instrument's backup without deleting anything.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.db import as_system
from fortitude_engine.marketdata.store import MarketDataStore
from fortitude_worker.pg import desk as pg_desk
from fortitude_worker.pg.desk import NoData, PgDeskStore

pytestmark = pytest.mark.db

DAY0 = datetime(2019, 1, 1, tzinfo=UTC)


def _close(i: int) -> Decimal:
    return Decimal(1000) + Decimal(((i * 7) % 11) - 5) + Decimal(i) / 10


async def _instrument(conn: AsyncConnection) -> tuple[UUID, str]:
    n = uuid4().int % 900_000
    symbol = f"BK-{n}"
    iid = (
        await conn.execute(
            text(
                "insert into instruments (env, symbol, product_id, display_name, "
                "underlying_symbol, contract_value, quoting_asset, settling_asset, tick_size, "
                "taker_fee_rate, max_leverage_venue, market_hours_profile) "
                "values ('testnet', :s, :p, 'Gold', :u, 0.001, 'USD', 'USD', 0.1, 0.0005, 20, "
                "'always') returning id"
            ),
            {"s": symbol, "p": 400_000 + n, "u": f"U-{n}"},
        )
    ).scalar_one()
    return UUID(str(iid)), symbol


async def _series(
    conn: AsyncConnection, iid: UUID, *, source: str, symbol: str, days: range, scale: str
) -> UUID:
    sid = (
        await conn.execute(
            text(
                "insert into series (source, symbol, instrument_id, licence_tag) "
                "values (:src, :sym, :i, :lic) returning id"
            ),
            {
                "src": source,
                "sym": symbol,
                "i": iid,
                "lic": "displayable" if source == "delta" else "internal",
            },
        )
    ).scalar_one()
    k = Decimal(scale)
    for i in days:
        c = _close(i) * k
        await conn.execute(
            text(
                "insert into candles (series_id, resolution, ts, open, high, low, close, volume) "
                "values (:s, '1d', :t, :o, :h, :l, :c, 1)"
            ),
            {"s": sid, "t": DAY0 + timedelta(days=i), "o": c, "h": c * 2, "l": c / 2, "c": c},
        )
    return UUID(str(sid))


@pytest.fixture
def lab_key(monkeypatch: pytest.MonkeyPatch) -> Any:
    def bind(symbol: str) -> str:
        monkeypatch.setitem(pg_desk.LAB_TO_SYMBOL, "BKTEST", symbol)
        return "BKTEST"

    return bind


async def test_own_history_never_reads_a_longer_backup_series(
    engine: AsyncEngine, lab_key: Any
) -> None:
    async with as_system(engine) as conn:
        iid, symbol = await _instrument(conn)
        await _series(conn, iid, source="delta", symbol=symbol, days=range(900, 1000), scale="1")
        await _series(
            conn, iid, source="binance", symbol=f"{symbol}T", days=range(0, 1000), scale="0.6"
        )
    store = PgDeskStore(engine)
    with pytest.raises(NoData, match="100 1d bars, need 250"):
        await store.inputs(lab_key(symbol))


async def test_backup_inputs_join_by_returns_at_the_instruments_level(
    engine: AsyncEngine, lab_key: Any
) -> None:
    async with as_system(engine) as conn:
        iid, symbol = await _instrument(conn)
        await _series(conn, iid, source="delta", symbol=symbol, days=range(900, 1000), scale="1")
        await _series(
            conn, iid, source="binance", symbol=f"{symbol}T", days=range(0, 1000), scale="0.6"
        )
    bars, _funding, spec, report = await PgDeskStore(engine).backup_inputs(lab_key(symbol))
    assert len(bars) == 1000 and spec.symbol == symbol
    assert (report.backup_bars, report.own_bars, report.overlap_days) == (900, 100, 100)
    assert report.correlation == Decimal("1.0000")
    # Back at the instrument's own level, so a rupee figure does not move by the 40% gap.
    assert abs(bars[0].close - _close(0)) < Decimal("0.001")
    assert bars[900:][0].close == _close(900)


async def test_no_backup_series_is_no_data(engine: AsyncEngine, lab_key: Any) -> None:
    async with as_system(engine) as conn:
        iid, symbol = await _instrument(conn)
        await _series(conn, iid, source="delta", symbol=symbol, days=range(0, 100), scale="1")
    with pytest.raises(NoData, match="no backup series"):
        await PgDeskStore(engine).backup_inputs(lab_key(symbol))


async def test_a_changed_backup_symbol_replaces_the_old_series_without_deleting_it(
    engine: AsyncEngine,
) -> None:
    async with as_system(engine) as conn:
        iid, symbol = await _instrument(conn)
        old = await _series(
            conn, iid, source="binance", symbol=f"{symbol}X", days=range(0, 5), scale="1"
        )
        store = MarketDataStore(conn, env="testnet")
        new = await store.ensure_backup_series(
            iid, symbol=f"{symbol}P", source="binance", licence_tag="internal"
        )
        again = await store.ensure_backup_series(
            iid, symbol=f"{symbol}P", source="binance", licence_tag="internal"
        )
        rows = {
            r.id: r
            for r in (
                await conn.execute(
                    text(
                        "select s.id, s.instrument_id, count(c.ts) as n from series s "
                        "left join candles c on c.series_id = s.id "
                        "where s.symbol in (:a, :b) group by s.id, s.instrument_id"
                    ),
                    {"a": f"{symbol}X", "b": f"{symbol}P"},
                )
            ).all()
        }
    assert new == again != old
    assert rows[new].instrument_id == iid
    assert rows[old].instrument_id is None and rows[old].n == 5  # unlinked, bars kept
