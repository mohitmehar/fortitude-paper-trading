"""``ask``: screen, read intent, build the pack, compose, remember (T9 Q&A).

The question is user input. It is screened and its intent read by code; it is
never an argument to a tool and never placed in a prompt (the model gets the
fact pack only), so there is nothing for an injected string to steer.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from fortitude_worker.news.models import NewsStore
from fortitude_worker.research.answer import (
    UNSAFE,
    Answer,
    AnswerDeps,
    abstain,
    classify_intent,
    compose,
    decline,
)
from fortitude_worker.research.facts import FactPack, Window, build_fact_pack, default_window
from fortitude_worker.research.instruments import META
from fortitude_worker.research.ports import CalendarSource, MarketData

RATE_LIMITED = "You have asked a lot of questions this hour. Try again a little later"
UNKNOWN_QUESTION = (
    "I can answer what happened around a move, what is scheduled, or how an instrument "
    "reacted to past events. Try asking about one instrument and one day"
)


@dataclass(frozen=True, slots=True)
class AnswerRecord:
    """For audit and the trader's own history. No prompt builder may read this."""

    user_id: str
    instrument: str
    question: str
    fact_ids: tuple[str, ...]
    answer: dict[str, object]
    abstain_reason: str
    asked_at: datetime


class AnswerStore(Protocol):
    async def save(self, record: AnswerRecord) -> None: ...


@dataclass
class MemoryAnswerStore:
    rows: list[AnswerRecord] = field(default_factory=list)

    async def save(self, record: AnswerRecord) -> None:
        self.rows.append(record)


@dataclass
class Research:
    md: MarketData
    calendar: CalendarSource
    news: NewsStore
    answers: AnswerDeps
    store: AnswerStore
    events: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    _asked: dict[str, deque[datetime]] = field(default_factory=lambda: defaultdict(deque))
    _cache: dict[tuple[str, str, str], tuple[datetime, Answer]] = field(default_factory=dict)

    def _limited(self, user_id: str, now: datetime) -> bool:
        q = self._asked[user_id]
        while q and now - q[0] >= timedelta(hours=1):
            q.popleft()
        if len(q) >= self.answers.cfg.questions_per_hour:
            return True
        q.append(now)
        return False

    async def ask(
        self, user_id: str, symbol: str, question: str, now: datetime, window: Window | None = None
    ) -> Answer:
        if symbol not in META:
            return abstain("unknown_instrument", UNKNOWN_QUESTION)
        if self._limited(user_id, now):
            return abstain("rate_limited", RATE_LIMITED)
        intent = classify_intent(question)
        self.events.append(("research_question_asked", {"instrument": symbol, "intent": intent}))
        result = await self._answer(symbol, intent, now, window)
        self.events.append(
            (
                "research_answer_shown"
                if result.status == "answered"
                else "research_answer_abstained",
                {"sentences": len(result.sentences), "reason": result.reason},
            )
        )
        pack_ids = result.fact_ids
        await self.store.save(
            AnswerRecord(user_id, symbol, question, pack_ids, result.to_json(), result.reason, now)
        )
        return result

    async def _answer(
        self, symbol: str, intent: str, now: datetime, window: Window | None
    ) -> Answer:
        if intent == "unclear":
            return abstain("unclear_intent", UNKNOWN_QUESTION)
        cfg = self.answers.cfg
        pack_intent = "why_moved" if intent == "tip" else intent
        pack = await self._pack(symbol, pack_intent, now, window)
        if intent == "tip":
            return decline(pack)
        key = (symbol, intent, pack.digest)
        hit = self._cache.get(key)
        if hit is not None and now - hit[0] < cfg.answer_cache_ttl:
            return hit[1]
        out = await compose(self.answers, pack)
        if out.status == "answered":
            self._cache[key] = (now, out)
        return out

    async def _pack(
        self, symbol: str, intent: str, now: datetime, window: Window | None
    ) -> FactPack:
        return await build_fact_pack(
            md=self.md,
            calendar=self.calendar,
            news=self.news,
            symbol=symbol,
            window=window or default_window(symbol, now),
            intent=intent,
            now=now,
            cfg=self.answers.cfg,
        )


__all__ = ["UNSAFE", "AnswerRecord", "MemoryAnswerStore", "Research"]
