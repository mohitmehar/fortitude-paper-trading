"""Serve the real api for the browser tests, on a venue feed that needs no network.

    uv run python apps/web/e2e/support/serve_api.py

Playwright starts this (see ``playwright.config.ts``) so the browser tests run
against the actual engine and the actual database, not a stand-in.

Four things are different from ``python -m fortitude_api``:

* **No auto-reload.** Reload spawns a child that a test runner cannot reliably
  stop on Windows, and it would restart the server mid-test.
* **The venue is a fixture pack.** Written here, before the api starts, by
  ``fortitude_core.testing.venue_pack``: sample product specs, tickers
  and book depth, with a deterministic price history ending now. The
  feed is ``MARKET_DATA_FEED=recorded``, so every read goes through the real
  adapter and its real parsing over an ``httpx.MockTransport``. CLAUDE.md:
  "Fake the venue feed; CI never calls the network."
* **A price feed runs beside it.** Nothing schedules ``marketdata.prices`` here
  (the engine's own ingest loop is not started, only the api), and rule 11
  blocks new entries on a price older than 30 seconds, so without a feed every
  card would be refused. This re-ingests prices every second, exactly as the
  ingest job does, through the same ``run_job``.
* **Switched-on strategies are acted on.** The engine's own loop for them
  (``StrategyRunner``, ADR 0015) runs in a thread, every second. The worker that
  writes the signals does not run; ``strategy.py`` stands in for it.

**Why a fixture pack and not the live feed.** It is not only this file that
reads the venue: ``fortitude_engine.trading.livebook`` opens the market-data
seam on every order, to price the fill on a book read *now*. So the blocking
gate used to make an outbound call per order as well as per second. A gate that
can go red because a venue hiccuped is a gate people learn to ignore.

``FORTITUDE_E2E_VENUE=live`` restores the old behaviour - the real public feed,
no fixture pack, no network guard - and that is what
``.github/workflows/e2e-live.yml`` runs by hand, outside the gate. It needs a
migrated database with the instruments synced and daily candles backfilled; the
hermetic path does both itself, below.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

PUMP_SECONDS = 1

#: Run once before the suite: the catalogue, the candle history the leverage
#: ladder counts over, and the rupee rate. The same three the gate used to fetch
#: from the venue in a workflow step, in the same order.
SEED_JOBS = ("marketdata.instrument_sync", "marketdata.candles", "marketdata.fx")


def _hermetic() -> bool:
    return os.environ.get("FORTITUDE_E2E_VENUE", "fixture").lower() != "live"


def _pack_path() -> Path:
    configured = os.environ.get("FORTITUDE_E2E_VENUE_PACK", "").strip()
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "fortitude-e2e" / "venue-pack"


def _say(message: str) -> None:
    sys.stderr.write(f"{message}\n")
    sys.stderr.flush()


def _settings():
    from fortitude_core.config import load_settings

    return load_settings({**os.environ, "SERVICE_NAME": "engine"})


def _pump() -> None:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from fortitude_engine.marketdata.jobs import run_job

    settings = _settings()

    async def once() -> None:
        engine = create_async_engine(settings.database_url(), poolclass=NullPool)
        try:
            await run_job("marketdata.prices", settings=settings, engine=engine)
        finally:
            await engine.dispose()

    while True:
        try:
            asyncio.run(once())
        except Exception as error:
            _say(f"price pump: {type(error).__name__}: {error}")
        time.sleep(PUMP_SECONDS)


def _act_on_signals() -> None:
    from fortitude_core.db import get_engine
    from fortitude_engine.runtime import build_supervisor
    from fortitude_engine.trading.strategy_runs import StrategyRunner

    settings = _settings()

    async def run() -> None:
        # Its own pool, on this thread's loop: the api's belongs to the api's.
        _, trading = build_supervisor(settings, get_engine(settings.database_url_system or ""))
        runner = StrategyRunner(trading)
        while True:
            try:
                await runner.run_pass()
            except Exception as error:
                _say(f"strategy signals: {type(error).__name__}: {error}")
            await asyncio.sleep(PUMP_SECONDS)

    asyncio.run(run())


def _seed() -> None:
    """Catalogue, candles and funding, from the pack. Once, before the api serves.

    This replaces the gate's old "Fetch real prices" workflow step, so the
    harness seeds itself and a developer running ``pnpm e2e`` needs no step of
    their own. The system role, because market data belongs to nobody.
    """
    from fortitude_core.db import get_engine
    from fortitude_engine.marketdata.jobs import run_job

    settings = _settings()

    async def run() -> None:
        engine = get_engine(settings.database_url_system or settings.database_url())
        try:
            for kind in SEED_JOBS:
                result = await run_job(kind, settings=settings, engine=engine)
                _say(f"seed {kind} -> {str(result)[:160]}")
        finally:
            await engine.dispose()

    asyncio.run(run())


def _prepare_hermetic_feed() -> None:
    """Write the pack, point the whole process at it, and close the network."""
    from fortitude_core.testing.venue_pack import write_pack

    pack = write_pack(_pack_path())
    # These win over .env and over whatever Playwright passed: the hermetic run
    # has exactly one feed, and it is this one.
    os.environ["MARKET_DATA_FEED"] = "recorded"
    os.environ["MARKET_DATA_FIXTURES"] = str(pack)
    # The recorded feed never reads a host, and leaving this set would only
    # invite someone to believe the gate needs it.
    os.environ.pop("MARKET_DATA_HOST", None)
    _say(f"venue fixture pack: {pack}")

    if os.environ.get("FORTITUDE_E2E_ALLOW_NETWORK", "") != "1":
        from fortitude_core.testing.no_network import forbid_outbound_network

        forbid_outbound_network()
        _say("outbound network: refused (loopback only)")


def main() -> None:
    from fortitude_core.config import dotenv_into_environ
    from fortitude_core.db import use_selector_event_loop

    # Values already in the environment win; the file only fills the gaps.
    dotenv_into_environ(".env")
    os.environ.setdefault("SERVICE_NAME", "api")
    os.environ["STRATEGY_RUNS_ENABLED"] = "true"
    use_selector_event_loop()

    if _hermetic():
        _prepare_hermetic_feed()
        _seed()
    else:
        # The live run reads the production public host, as it always has. This
        # cannot enable trading: the live lock reads DELTA_ENV and the two
        # LIVE_ flags, which stay unset.
        os.environ.setdefault("MARKET_DATA_HOST", "production")
        _say("venue feed: live public endpoints (FORTITUDE_E2E_VENUE=live)")

    import uvicorn

    threading.Thread(target=_pump, name="price-pump", daemon=True).start()
    threading.Thread(target=_act_on_signals, name="strategy-signals", daemon=True).start()
    uvicorn.run(
        "fortitude_api.main:app",
        host="127.0.0.1",
        port=int(os.environ.get("API_PORT", "8123")),
        log_config=None,
        # "none" leaves the loop to the policy set above. uvicorn's own choice on
        # Windows is the Proactor loop, which psycopg refuses to run async on.
        loop="none",
    )


if __name__ == "__main__":
    main()
