"""``Sink`` for the desk's scanner on ``market_observations`` and ``strategy_ideas``.

Needs migration 0026 (``docs/schema-requests/module-7.md`` item 5). A scanned
idea is a pointer: there is no column that could hold code or a rule, and a
second sighting of the same URL changes nothing, so a person's decision about
it (``state``) is never overwritten by the next weekly scan.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.scanner.models import IdeaRecord, Observation

_OBS = text(
    """
    insert into market_observations
      (venue, symbol, metric, value, unit, source_url, fetched_at, venue_time, derived)
    values (:venue, :symbol, :metric, :value, :unit, :url, :fetched_at, :venue_time, :derived)
    """
)

_IDEA = text(
    """
    insert into strategy_ideas (source_name, source_url, title, one_liner, licence, state, found_on)
    values (:source, :url, :title, :one_liner, :licence, :state, :found_on)
    on conflict (source_url) do nothing
    """
)


class PgScanSink:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def write_observations(self, items: list[Observation]) -> None:
        if not items:
            return
        async with as_system(self._engine) as conn:
            await conn.execute(
                _OBS,
                [
                    {
                        "venue": o.venue,
                        "symbol": o.symbol,
                        "metric": o.metric,
                        "value": o.value,
                        "unit": o.unit,
                        "url": o.source_url,
                        "fetched_at": o.fetched_at,
                        "venue_time": o.venue_time,
                        "derived": o.derived,
                    }
                    for o in items
                ],
            )

    async def write_ideas(self, items: list[IdeaRecord]) -> None:
        if not items:
            return
        async with as_system(self._engine) as conn:
            await conn.execute(
                _IDEA,
                [
                    {
                        "source": i.source_name,
                        "url": i.source_url,
                        "title": i.title,
                        "one_liner": i.one_liner,
                        "licence": i.licence,
                        "state": i.state,
                        "found_on": i.found_on,
                    }
                    for i in items
                ],
            )
