"""What ``GET /readyz`` checks: the database answers, prices arrive, stops are watched.

``/healthz`` says the process is alive and nothing more, on purpose. ``/readyz``
is what the deploy gate and the uptime monitor ask, so it must fail when the api
is up but useless: the database is gone, or ingest has stopped and every new
entry would be refused as stale (rule 11).

The answer is booleans and nothing else. No row counts, no timestamps, no
error text: the endpoint is public behind Caddy and must not describe the box.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

__all__ = ["MAX_STOP_WATCH_SILENCE", "NoReadiness", "PgReadiness", "ReadinessPort"]

#: The stop watcher passes every 2 s and records it every 10 s. One stuck trader
#: costs a pass up to 20 s, so a minute and a half of silence is a real fault. (Assumption)
MAX_STOP_WATCH_SILENCE: Final = timedelta(seconds=90)


class ReadinessPort(Protocol):
    async def checks(self) -> dict[str, bool]: ...


class NoReadiness:
    """No probe wired (tests, or a ctx built by hand): nothing to check."""

    async def checks(self) -> dict[str, bool]:
        return {}


@dataclass
class PgReadiness:
    """The real probe: ``select 1``, then the age of the freshest price.

    With ``watcher_engine`` (set when the engine process owns the stops), also
    when its stop watcher last finished a pass. A watcher that is stuck leaves
    the engine answering ``/healthz`` and prices fresh, so nothing else says it.
    """

    engine: AsyncEngine
    max_price_age: timedelta
    clock: Callable[[], datetime]
    watcher_engine: AsyncEngine | None = None

    async def checks(self) -> dict[str, bool]:
        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("select 1"))
                newest = (
                    await conn.execute(text("select max(ts) from prices_latest"))
                ).scalar_one_or_none()
        except Exception:  # any failure here means "not ready", never a 500
            return {"database": False, "prices": False}
        checks = {"database": True, "prices": fresh(newest, self.clock(), self.max_price_age)}
        if self.watcher_engine is not None:
            checks["stops"] = await self._stops_watched(self.watcher_engine)
        return checks

    async def _stops_watched(self, engine: AsyncEngine) -> bool:
        try:
            async with engine.connect() as conn:
                last = (
                    await conn.execute(
                        text(
                            "select beat_at from service_heartbeats where service = 'stop_watcher'"
                        )
                    )
                ).scalar_one_or_none()
        except Exception:  # cannot tell, so not ready
            return False
        return fresh(last, self.clock(), MAX_STOP_WATCH_SILENCE)


def fresh(newest: datetime | None, now: datetime, max_age: timedelta) -> bool:
    """A price exists and is no older than ``max_age``."""
    return newest is not None and now - newest <= max_age
