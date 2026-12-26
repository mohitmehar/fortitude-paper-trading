"""``NewsStore`` on Postgres: ``news_items``, ``news_fetch_state`` and ``screen_log``.

Needs migration 0025 (``docs/schema-requests/module-5.md`` items 1 and 5-6);
``pg.capability.require(engine, "news")`` says whether it is there.

The rules the in-memory store defined are kept in SQL, so the database cannot
end up less strict than the tests:

* one row per URL; a second sighting unions the instruments and keeps the
  earliest publish time;
* a quarantine verdict always wins, and a quarantined row carries an empty
  title (the flagged text is not kept);
* a read returns clean rows only.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_core.db import as_system
from fortitude_worker.news.models import NewsItem, ScreenLogRow

_UPSERT = text(
    """
    insert into news_items (ts, source, url, title, instruments, fetched_at, domain, screen_status)
    values (:ts, :source, :url, :title, :instruments, :fetched_at, :domain, :status)
    on conflict (url) do update set
      instruments = (
        select coalesce(array_agg(distinct i order by i), '{}')
          from unnest(news_items.instruments || excluded.instruments) as i),
      ts = least(news_items.ts, excluded.ts),
      fetched_at = excluded.fetched_at,
      screen_status = case when 'quarantined' in (news_items.screen_status, excluded.screen_status)
                           then 'quarantined' else 'clean' end,
      title = case when 'quarantined' in (news_items.screen_status, excluded.screen_status)
                   then '' else news_items.title end
    """
)

_VISIBLE = text(
    """
    select url, title, domain, ts, instruments, fetched_at, source
      from news_items
     where screen_status = 'clean' and :instrument = any(instruments) and ts >= :since
     order by ts desc
    """
)

_KNOWN = text("select url from news_items where url = any(:urls) and screen_status = 'clean'")

_MARK = text(
    """
    insert into news_fetch_state (instrument, last_success_at) values (:i, :at)
    on conflict (instrument) do update set last_success_at = excluded.last_success_at
    """
)

_LAST = text("select last_success_at from news_fetch_state where instrument = :i")

_LOG = text(
    """
    insert into screen_log (source_kind, item_ref, verdict, reason_code, layer, created_at)
    values (:kind, :ref, :verdict, :reason, :layer, :at)
    """
)


class PgNewsStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def upsert(self, items: list[NewsItem]) -> None:
        if not items:
            return
        async with as_system(self._engine) as conn:  # one transaction for the batch
            for it in items:
                await conn.execute(
                    _UPSERT,
                    {
                        "ts": it.published,
                        "source": it.source,
                        "url": it.url,
                        "title": it.title if it.screen_status == "clean" else "",
                        "instruments": list(it.instruments),
                        "fetched_at": it.fetched_at,
                        "domain": it.domain,
                        "status": it.screen_status,
                    },
                )

    async def visible(self, instrument: str, since: datetime) -> list[NewsItem]:
        async with as_system(self._engine) as conn:
            rows = (await conn.execute(_VISIBLE, {"instrument": instrument, "since": since})).all()
        return [
            NewsItem(
                url=r.url,
                title=r.title,
                domain=r.domain,
                published=r.ts,
                instruments=tuple(r.instruments),
                fetched_at=r.fetched_at,
                screen_status="clean",
                source=r.source,
            )
            for r in rows
        ]

    async def known_clean(self, urls: list[str]) -> set[str]:
        if not urls:
            return set()
        async with as_system(self._engine) as conn:
            rows = (await conn.execute(_KNOWN, {"urls": urls})).all()
        return {r.url for r in rows}

    async def last_success(self, instrument: str) -> datetime | None:
        async with as_system(self._engine) as conn:
            row = (await conn.execute(_LAST, {"i": instrument})).first()
        return None if row is None else row.last_success_at

    async def mark_success(self, instrument: str, at: datetime) -> None:
        async with as_system(self._engine) as conn:
            await conn.execute(_MARK, {"i": instrument, "at": at})

    async def log_screen(self, row: ScreenLogRow) -> None:
        async with as_system(self._engine) as conn:
            await conn.execute(
                _LOG,
                {
                    "kind": row.source_kind,
                    "ref": row.item_ref,
                    "verdict": "clean" if row.verdict == "clean" else "quarantined",
                    "reason": row.reason_code,
                    "layer": row.layer,
                    "at": row.created_at,
                },
            )
