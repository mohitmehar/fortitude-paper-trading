"""Run "what happened around the move" against the real database and the real model.

    uv run python -m fortitude_worker.research.live XAUTUSD            # biggest recent move
    uv run python -m fortitude_worker.research.live XAUTUSD why_moved  # then ask a question

Read-only on market data and news; the one write is the in-memory answer record.
The model is asked to order fact ids and to label the finished draft, nothing
else (D6, rule 3). Every sentence in the output was written by code.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncEngine

from fortitude_worker.pg.market import PgCalendarSource, PgMarketData
from fortitude_worker.pg.news import PgNewsStore
from fortitude_worker.research.answer import Answer, AnswerDeps
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.facts import Window
from fortitude_worker.research.gateway import GatewayDraftChecker, GatewayWording
from fortitude_worker.research.moves import pct_change
from fortitude_worker.research.ports import MarketData
from fortitude_worker.research.provider import build_gateway_context
from fortitude_worker.research.service import MemoryAnswerStore, Research


def build_research(engine: AsyncEngine, cfg: ResearchConfig | None = None) -> Research | None:
    """The answer service on real tables and the real small model, or ``None`` without a key."""
    cfg = cfg or ResearchConfig.from_env()
    ctx = build_gateway_context(cfg, task="research_timeline")
    if ctx is None:
        return None
    check = build_gateway_context(cfg, task="research_draft_check") or ctx
    deps = AnswerDeps(GatewayWording(ctx), GatewayDraftChecker(check), cfg)
    return Research(
        PgMarketData(engine),
        PgCalendarSource(engine),
        PgNewsStore(engine),
        deps,
        MemoryAnswerStore(),
    )


async def biggest_move(
    md: MarketData, symbol: str, since: datetime, until: datetime, span: timedelta
) -> Window | None:
    """The ``span``-long window with the largest absolute move in our own 1m candles."""
    bars = await md.bars(symbol, "1m", since, until)
    by_ts = {b.ts: b for b in bars}
    best: tuple[Decimal, datetime] | None = None
    for ts, bar in by_ts.items():
        end = by_ts.get(ts + span)
        if end is None or bar.close <= 0:
            continue
        size = abs(pct_change(bar.close, end.close))
        if best is None or size > best[0]:
            best = (size, ts)
    return None if best is None else Window(best[1], best[1] + span)


def show(answer: Answer) -> str:
    lines = [f"status: {answer.status}  reason: {answer.reason or '-'}", answer.text]
    for c in answer.citations:
        lines.append(f"  [{c.n}] {c.stamp}")
    lines.append(answer.footer)
    return "\n".join(lines)


async def _main(symbol: str, question: str, hours: int) -> None:
    from fortitude_core.config import load_settings
    from fortitude_core.db import get_engine

    engine = get_engine(load_settings().database_url())
    research = build_research(engine)
    if research is None:
        sys.exit("no ANTHROPIC_API_KEY: the answer needs the small model to order facts")
    now = datetime.now(UTC)
    window = await biggest_move(
        research.md, symbol, now - timedelta(days=30), now, timedelta(hours=hours)
    )
    if window is None:
        sys.exit(f"no {hours}h window with 1m candles for {symbol}")
    answer = await research.ask("live-check", symbol, question, now, window)
    sys.stdout.write(f"window: {window.start.isoformat()} -> {window.end.isoformat()}\n")
    sys.stdout.write(show(answer) + "\n")


if __name__ == "__main__":
    import os

    from fortitude_core.config import dotenv_into_environ
    from fortitude_core.db import use_selector_event_loop

    dotenv_into_environ(".env")
    os.environ.setdefault("SERVICE_NAME", "worker")
    use_selector_event_loop()
    asyncio.run(
        _main(
            sys.argv[1] if len(sys.argv) > 1 else "XAUTUSD",
            sys.argv[2] if len(sys.argv) > 2 else "Why did it move?",
            int(sys.argv[3]) if len(sys.argv) > 3 else 3,
        )
    )
