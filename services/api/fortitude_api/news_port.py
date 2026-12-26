"""The seam to Module 5: the news view (S16) and the research view (T9).

Both are pure reads of what the worker already stored - ``news_items``,
``news_fetch_state``, candles, prices, the calendar, filings and macro series -
built by the worker's own functions, so the screen and the worker compute the
same figures. Neither needs the model.

The "what happened around this move" answer (D6) does need the model at request
time (it orders fact ids), and the api holds no model key (rule 3), so it is not
served here. The screen says so in a plain sentence rather than inventing one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from fortitude_worker.news.models import NewsStore
from fortitude_worker.news.view import build_news_view
from fortitude_worker.research.cache import ResearchCache
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.edgar import FilingStore
from fortitude_worker.research.fred import MacroStore
from fortitude_worker.research.instruments import META
from fortitude_worker.research.ports import CalendarSource, MarketData
from fortitude_worker.research.view import ResearchDeps, build_research_view

__all__ = [
    "ANSWER_UNAVAILABLE",
    "NEWS_UNAVAILABLE",
    "NewsPort",
    "UnavailableNews",
    "WorkerNews",
]

NEWS_UNAVAILABLE = "Headlines are not available right now"
ANSWER_UNAVAILABLE = "The answer to what happened around a move is not available on this screen yet"


class NewsPort(Protocol):
    async def news(self, instruments: list[str] | None, now: datetime) -> dict[str, Any]: ...

    async def research(self, symbol: str, now: datetime) -> dict[str, Any]: ...


class UnavailableNews:
    """Every call refuses with a sentence. The default until a database is wired."""

    def _no(self) -> Any:
        from fortitude_api.context import ServiceError  # context imports this module

        raise ServiceError(503, NEWS_UNAVAILABLE, code="news_unavailable")

    async def news(self, instruments: list[str] | None, now: datetime) -> dict[str, Any]:
        return self._no()  # type: ignore[no-any-return]

    async def research(self, symbol: str, now: datetime) -> dict[str, Any]:
        return self._no()  # type: ignore[no-any-return]


def _names() -> dict[str, str]:
    return {s: m.word for s, m in META.items()}


class WorkerNews:
    """The worker's views over its stores. Filings and macro load per request."""

    def __init__(
        self,
        news: NewsStore,
        md: MarketData,
        calendar: CalendarSource,
        filings: Any,
        macro: Any,
        cache: ResearchCache,
        cfg: ResearchConfig | None = None,
    ) -> None:
        self._news, self._md, self._cal = news, md, calendar
        # Callables returning the stores, so the Postgres wiring can reload them.
        self._filings, self._macro = filings, macro
        self._cache = cache
        self._cfg = cfg or ResearchConfig()

    async def news(self, instruments: list[str] | None, now: datetime) -> dict[str, Any]:
        view = await build_news_view(self._news, self._md, instruments, now, self._cfg)
        return {
            **view.to_json(),
            "names": _names(),
            "answer_note": ANSWER_UNAVAILABLE,
        }

    async def research(self, symbol: str, now: datetime) -> dict[str, Any]:
        if symbol not in META:
            from fortitude_api.context import ServiceError

            raise ServiceError(404, "We do not cover that instrument", code="unknown_instrument")
        filings: FilingStore = await self._filings()
        macro: MacroStore = await self._macro()
        deps = ResearchDeps(self._md, self._cal, self._news, filings, macro, self._cache, self._cfg)
        view = await build_research_view(deps, symbol, now)
        return {**view.to_json(), "name": META[symbol].word, "answer_note": ANSWER_UNAVAILABLE}

    def research_service(self, answers: Any, store: Any) -> Any:
        """Module 5's ``Research`` over these same stores, for one question (``research_port``)."""
        from fortitude_worker.research.service import Research

        return Research(self._md, self._cal, self._news, answers, store)


def build_pg_news(engine: Any, clock: Any) -> WorkerNews:
    """Postgres wiring. Imported lazily by ``build_real_ctx``."""
    from fortitude_worker.pg.market import PgCalendarSource, PgMarketData
    from fortitude_worker.pg.news import PgNewsStore
    from fortitude_worker.pg.research import load_filings, load_macro

    async def filings() -> FilingStore:
        return await load_filings(engine)

    async def macro() -> MacroStore:
        return await load_macro(engine)

    return WorkerNews(
        PgNewsStore(engine),
        PgMarketData(engine),
        PgCalendarSource(engine),
        filings,
        macro,
        ResearchCache(clock),
        ResearchConfig.from_env(),
    )
