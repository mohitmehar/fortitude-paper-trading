"""``run_job`` end to end: the feed built from settings, one transaction, committed.

Everything else in ``tests/pg`` hands the ingest a connection and rolls it
back, which tests the SQL and not the wiring. This file tests the wiring - the
part ``services/worker`` will actually call - because a mistake there means
nothing runs at all, and nothing about the rows would tell you.

**One job and one row.** ``marketdata.fx`` against the fake feed, which does
not list the FX pair: so the run reaches the venue, decides there is no rate,
writes **no** ``fx_rates`` row and commits a single ``service_heartbeats``
row saying why. That is the smallest thing that proves the whole path -
``open_market_data`` from settings, ``as_system``, the commit - without
writing an instrument, a price or a book into a shared database.

The heartbeat row is committed and stays: ``service_heartbeats`` is upserted
by service name and ``fortitude_system`` has no DELETE on it, by design. One
row per service is the table's whole shape, so this leaves the database in a
state it is meant to be in rather than in one it is not.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from fortitude_core.config import Settings
from fortitude_engine.marketdata import FxIngest, run_job

from .test_marketdata_pg import ENV, NOW

pytestmark = pytest.mark.db


async def test_run_job_opens_the_feed_runs_once_and_commits(pg: dict[str, str]) -> None:
    settings = Settings(
        {
            "FORTITUDE_ENV": "local",
            "SERVICE_NAME": "engine",
            "DATABASE_URL_SYSTEM": pg["system"],
            "MARKET_DATA_FEED": "fake",
            "DELTA_ENV": ENV,
        }
    )
    engine = create_async_engine(pg["system"], poolclass=None)
    try:
        result = await run_job("marketdata.fx", settings=settings, engine=engine, clock=lambda: NOW)

        assert isinstance(result, FxIngest)
        # The fake lists no USDINR product, so there is no rate - and nothing
        # is invented. Sizing then blocks on FX_RATE_MAX_AGE_HOURS (rule 11).
        assert not result.ok
        assert result.reason is not None

        # Committed, in its own transaction, by the job and not by this test.
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "select beat_at, detail from service_heartbeats "
                        " where service = 'marketdata:fx'"
                    )
                )
            ).one()
        assert row.beat_at == NOW
        assert row.detail["ok"] is False
    finally:
        await engine.dispose()


async def test_an_unknown_job_kind_never_opens_a_connection(pg: dict[str, str]) -> None:
    """A scheduler typo should be a ``KeyError`` naming the jobs there are, not
    a connection that was opened and a feed that was built first."""
    settings = Settings(
        {
            "FORTITUDE_ENV": "local",
            "SERVICE_NAME": "engine",
            "DATABASE_URL_SYSTEM": pg["system"],
            "MARKET_DATA_FEED": "fake",
            "DELTA_ENV": ENV,
        }
    )
    with pytest.raises(KeyError, match="marketdata"):
        await run_job("marketdata.nope", settings=settings, engine=None)  # type: ignore[arg-type]
