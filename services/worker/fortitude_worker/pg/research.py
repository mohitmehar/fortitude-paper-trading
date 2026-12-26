"""Persistence for the research warmers: ``filings`` and the FRED macro tables.

Needs migration 0025 (``docs/schema-requests/module-5.md`` items 9 and 10).
The fetchers in ``research.edgar`` and ``research.fred`` fill an in-memory store
(their contract); these functions copy that store to Postgres, and read it back
so a fresh process can build the research view without refetching.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.research.edgar import Filing, FilingStore
from fortitude_worker.research.fred import SERIES_TITLES, MacroStore, Observation
from fortitude_worker.research.instruments import META

_FILING = text(
    """
    insert into filings (cik, instrument_id, form, filed_at, accession, url, fetched_at)
    values (:cik, (select id from instruments where symbol = :symbol
                    order by (env = 'live') desc limit 1),
            :form, :filed_at, :accession, :url, :fetched_at)
    on conflict (accession) do update set fetched_at = excluded.fetched_at
    """
)
_SERIES = text(
    """
    insert into macro_series (series_id, title) values (:id, :title)
    on conflict (series_id) do update set title = excluded.title
    """
)
_OBSERVATION = text(
    """
    insert into macro_observations (series_id, date, value, fetched_at)
    values (:id, :day, :value, :at)
    on conflict (series_id, date) do update
      set value = excluded.value, fetched_at = excluded.fetched_at
    """
)


def _symbol_for_cik(cik: str) -> str | None:
    return next((m.symbol for m in META.values() if m.cik == cik), None)


async def save_filings(engine: AsyncEngine, store: FilingStore) -> int:
    rows = [
        {
            "cik": f.cik,
            "symbol": _symbol_for_cik(f.cik),
            "form": f.form,
            "filed_at": datetime(f.filed.year, f.filed.month, f.filed.day, tzinfo=UTC),
            "accession": f.accession,
            "url": f.url,
            "fetched_at": fetched,
        }
        for filings, fetched in store.rows.values()
        for f in filings
    ]
    if rows:
        async with as_system(engine) as conn:
            await conn.execute(_FILING, rows)
    return len(rows)


async def load_filings(engine: AsyncEngine) -> FilingStore:
    store = FilingStore()
    async with as_system(engine) as conn:
        rows = (
            await conn.execute(
                text(
                    "select cik, form, filed_at, accession, url, fetched_at from filings "
                    "order by filed_at desc"
                )
            )
        ).all()
    grouped: dict[str, list[Filing]] = {}
    fetched: dict[str, datetime] = {}
    for r in rows:
        grouped.setdefault(r.cik, []).append(
            Filing(r.cik, r.form, r.filed_at.date(), r.accession, r.url)
        )
        fetched[r.cik] = max(fetched.get(r.cik, r.fetched_at), r.fetched_at)
    for cik, filings in grouped.items():
        store.put(cik, filings, fetched[cik])
    return store


async def save_macro(engine: AsyncEngine, store: MacroStore) -> int:
    count = 0
    async with as_system(engine) as conn:
        for sid, (obs, at) in store.rows.items():
            await conn.execute(_SERIES, {"id": sid, "title": SERIES_TITLES.get(sid, sid)})
            if obs:
                await conn.execute(
                    _OBSERVATION,
                    [{"id": sid, "day": o.day, "value": o.value, "at": at} for o in obs],
                )
                count += len(obs)
    return count


async def load_macro(engine: AsyncEngine) -> MacroStore:
    store = MacroStore()
    async with as_system(engine) as conn:
        rows = (
            await conn.execute(
                text(
                    "select series_id, date, value, fetched_at "
                    "from macro_observations order by date"
                )
            )
        ).all()
    grouped: dict[str, list[Observation]] = {}
    fetched: dict[str, datetime] = {}
    for r in rows:
        grouped.setdefault(r.series_id, []).append(Observation(r.date, r.value))
        fetched[r.series_id] = max(fetched.get(r.series_id, r.fetched_at), r.fetched_at)
    for sid, obs in grouped.items():
        store.put(sid, obs, fetched[sid])
    return store
