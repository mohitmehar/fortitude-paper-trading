"""Ask the research view a question at request time (T9, D6), through the bridge.

Module 5 built the whole answer in the worker's ``research`` package: screen the
question, read its intent by code, build a fact pack from stored candles,
headlines and the calendar, ask the small model to *order fact ids*, and write
every sentence in code. The only thing missing in production was a model the
api could reach, because the api holds no key. This is that wiring and nothing
more: the answer is ``Research.ask``'s, unchanged.

The question is never placed in a prompt (the model gets the fact pack only).
The answer is kept in ``research_answers`` as his own history, append-only, and
no prompt builder reads it (rule 3).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fortitude_api.context import Ctx, ServiceError
from fortitude_api.model_port import record_calls
from fortitude_api.store import UserTx
from fortitude_core.model_gateway import CallRecord
from fortitude_core.timeutil import trading_day

__all__ = ["ANSWER_OFF", "ask_research"]

ANSWER_OFF = "Answers about a move are not available right now. Try again shortly"


async def ask_research(
    ctx: Ctx, tx: UserTx, symbol: str, question: str, *, since: datetime | None = None
) -> dict[str, Any]:
    """``since`` starts the window there; left out, the research view uses its own "today"."""
    from fortitude_api.news_port import WorkerNews
    from fortitude_worker.research.answer import AnswerDeps
    from fortitude_worker.research.config import ResearchConfig
    from fortitude_worker.research.facts import Window
    from fortitude_worker.research.gateway import (
        GatewayContext,
        GatewayDraftChecker,
        GatewayWording,
    )
    from fortitude_worker.research.instruments import META
    from fortitude_worker.research.service import AnswerRecord, Research

    if not isinstance(ctx.news, WorkerNews) or not ctx.model.available:
        raise ServiceError(503, ANSWER_OFF, code="research_unavailable")
    symbol = symbol.upper()
    if symbol not in META:
        raise ServiceError(404, "We do not cover that instrument", code="unknown_instrument")
    words = question.strip()
    if not words:
        raise ServiceError(422, "Type a question first", code="empty")
    wait = ctx.limiters.research.take(str(tx.user_id))
    if wait:
        raise ServiceError(
            429,
            "You have asked a lot of questions this hour. Try again a little later",
            code="rate_limited",
            retry_after=wait,
        )

    now = ctx.now()
    day = trading_day(now)
    spent = await tx.ai_spent_paise(day)
    records: list[CallRecord] = []

    async def keep(record: CallRecord) -> None:
        records.append(record)

    def context(task: str) -> GatewayContext:
        return GatewayContext(
            ctx.model.provider(task),
            ctx.model.model_ids,
            lambda: spent + sum(r.cost_paise for r in records),
            keep,
        )

    cfg = ResearchConfig.from_env()
    deps = AnswerDeps(
        GatewayWording(context("research_timeline")),
        GatewayDraftChecker(context("research_draft_check")),
        cfg,
    )
    kept: list[AnswerRecord] = []

    class _Store:
        async def save(self, record: AnswerRecord) -> None:
            kept.append(record)

    research: Research = ctx.news.research_service(deps, _Store())
    try:
        window = Window(since, now) if since is not None and since < now else None
        answer = await research.ask(str(tx.user_id), symbol, words, now, window)
    finally:
        await record_calls(ctx.store, tx.user_id, records, day)
    for record in kept:
        await tx.save_research_answer(
            instrument=record.instrument,
            question=record.question[:500],
            fact_ids=list(record.fact_ids),
            answer=record.answer,
            abstain_reason=record.abstain_reason or "",
            created_at=record.asked_at,
        )
    for name, props in research.events:
        await tx.emit(name, props=props)
    return {**answer.to_json(), "instrument": symbol, "asked_at": _iso(now)}


def _iso(moment: datetime) -> str:
    return moment.isoformat()
