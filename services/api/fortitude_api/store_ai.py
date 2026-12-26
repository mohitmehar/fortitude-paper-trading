"""The trader's own AI spend: ``ai_calls`` (one row per call) and ``ai_costs`` (the daily cap).

D4's Rs 50 a day is enforced against ``ai_costs`` for the UTC trading day. The
api reads it before a model call and adds to it after, as ``fortitude_app``
under forced RLS on his own rows (0013 grants the app role select, insert and
update on both tables).

Nothing here reads ``ai_calls.output`` and nothing writes it: the api keeps the
cost and the outcome of a call, never what the model wrote (rule 3).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.model_gateway import CallRecord

__all__ = ["AiLedgerState", "MemUserAi", "PgUserAi", "UserAi"]


class UserAi(Protocol):
    async def ai_spent_paise(self, day: date) -> int:
        """What his model calls have cost on this UTC trading day, in paise."""
        ...

    async def record_ai_call(self, record: CallRecord, day: date) -> None:
        """One ``ai_calls`` row, and the cost added to that day's ``ai_costs``."""
        ...

    async def save_research_answer(
        self,
        *,
        instrument: str,
        question: str,
        fact_ids: Sequence[str],
        answer: Mapping[str, Any],
        abstain_reason: str | None,
        created_at: datetime,
    ) -> None:
        """One ``research_answers`` row: his history, append-only, read by no prompt."""
        ...


_INSERT_CALL = """
insert into ai_calls (user_id, task, prompt_version, model, tier, input_tokens,
                      output_tokens, cache_read_tokens, cost_paise, latency_ms,
                      outcome, schema_name)
values (:u, :task, :pv, :model, :tier, :inp, :out, :cache, :cost, :lat, :outcome, :schema)
"""

_ADD_COST = """
insert into ai_costs (user_id, day, cost_paise, calls)
values (:u, :d, :cost, 1)
on conflict (user_id, day) do update
   set cost_paise = ai_costs.cost_paise + excluded.cost_paise,
       calls = ai_costs.calls + 1
"""

_INSERT_ANSWER = """
insert into research_answers (user_id, instrument, question, fact_ids, answer,
                              abstain_reason, created_at)
values (:u, :i, :q, :f, cast(:a as jsonb), :r, :t)
"""

_OUTCOMES = {"ok", "abstain", "invalid", "error", "capped"}


def _params(record: CallRecord, user_id: UUID) -> Mapping[str, Any]:
    return {
        "u": user_id,
        "task": record.task,
        "pv": record.prompt_version,
        "model": record.model or "unknown",
        "tier": record.tier.value,
        "inp": record.input_tokens,
        "out": record.output_tokens,
        "cache": record.cache_read_tokens,
        "cost": record.cost_paise,
        "lat": record.latency_ms,
        "outcome": record.outcome if record.outcome in _OUTCOMES else "error",
        "schema": record.schema_name,
    }


class PgUserAi:
    conn: AsyncConnection
    user_id: UUID

    async def ai_spent_paise(self, day: date) -> int:
        row = (
            await self.conn.execute(
                text("select cost_paise from ai_costs where user_id = :u and day = :d"),
                {"u": self.user_id, "d": day},
            )
        ).first()
        return int(row[0]) if row is not None else 0

    async def record_ai_call(self, record: CallRecord, day: date) -> None:
        await self.conn.execute(text(_INSERT_CALL), dict(_params(record, self.user_id)))
        await self.conn.execute(
            text(_ADD_COST), {"u": self.user_id, "d": day, "cost": record.cost_paise}
        )

    async def save_research_answer(
        self,
        *,
        instrument: str,
        question: str,
        fact_ids: Sequence[str],
        answer: Mapping[str, Any],
        abstain_reason: str | None,
        created_at: datetime,
    ) -> None:
        await self.conn.execute(
            text(_INSERT_ANSWER),
            {
                "u": self.user_id,
                "i": instrument,
                "q": question,
                "f": list(fact_ids),
                "a": json.dumps(dict(answer)),
                "r": abstain_reason or "",
                "t": created_at,
            },
        )


@dataclass
class AiLedgerState:
    """The in-memory tables the api's fakes keep."""

    calls: list[tuple[UUID, CallRecord]] = field(default_factory=list)
    costs: dict[tuple[UUID, date], int] = field(default_factory=dict)
    answers: list[dict[str, Any]] = field(default_factory=list)


class MemUserAi:
    """The same two methods over :class:`AiLedgerState`, for tests."""

    user_id: UUID
    ai_state: AiLedgerState

    async def ai_spent_paise(self, day: date) -> int:
        return self.ai_state.costs.get((self.user_id, day), 0)

    async def record_ai_call(self, record: CallRecord, day: date) -> None:
        self.ai_state.calls.append((self.user_id, record))
        key = (self.user_id, day)
        self.ai_state.costs[key] = self.ai_state.costs.get(key, 0) + record.cost_paise

    async def save_research_answer(
        self,
        *,
        instrument: str,
        question: str,
        fact_ids: Sequence[str],
        answer: Mapping[str, Any],
        abstain_reason: str | None,
        created_at: datetime,
    ) -> None:
        self.ai_state.answers.append(
            {
                "user_id": self.user_id,
                "instrument": instrument,
                "question": question,
                "fact_ids": list(fact_ids),
                "answer": dict(answer),
                "abstain_reason": abstain_reason,
                "created_at": created_at,
            }
        )
