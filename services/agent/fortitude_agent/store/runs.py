"""``RunStore``: runs, the actions in them, event cards, slots and pauses.

**A run is written once, when it finishes.** ``fortitude_agent`` has INSERT and
SELECT on ``agent_runs`` and ``agent_actions`` and no UPDATE (0013: "an agent run
is written once"). So ``open_run`` only mints an id and remembers the run;
``add_action`` and ``save_event_card`` buffer; and ``finish_run`` writes the run,
its actions and its event card in one transaction. A process that dies mid-run
leaves no row for it, which is the honest record: the run did not finish. The
cards it had already proposed carry the run's id in ``source_ref_id``, which has
no foreign key, so they are not orphaned in the database's eyes.

**A slot is claimed twice, on purpose.** ``claim_slot`` answers from memory first
(two ticks in one process) and from ``agent_runs.slot_key`` second (a restart).
The unique index on ``slot_key`` is the backstop for two processes racing; the
loser's ``finish_run`` hits it, logs and drops its row, since the winner owns the
slot.

**A pause is ``app.pause_agent()``** (0028), the one write this role has on any
table, which can only set ``paused`` and refuses a stopped agent. There is no
UPDATE grant on ``agents.status`` because one wide enough to pause is wide enough
to set ``live_auto``.

What is read back is a count, a timestamp or a facts digest: never an action's
reason text and never a call's output.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import uuid4

import psycopg.errors
import structlog

from fortitude_agent.ports import ActionRecord
from fortitude_agent.store.db import AgentDb
from fortitude_core.timeutil import trading_day_bounds

log = structlog.get_logger()

_SLOT_TAKEN = "select 1 from agent_runs where slot_key = %s limit 1"

_RUN = """
insert into agent_runs
  (id, agent_id, user_id, trigger_kind, started_at, finished_at, facts_digest,
   outcome, ai_call_id, slot_key)
values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""

_ACTION = """
insert into agent_actions (agent_run_id, user_id, kind, trade_card_id, reason_code, reason_text)
values (%s, %s, %s, %s, %s, %s)
"""

_EVENT_CARD = """
insert into event_cards
  (user_id, agent_run_id, event_id, outcomes, position_impacts, history, pushed)
values (%s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s)
"""

_CALLS_TODAY = """
select count(*) as n from agent_runs
 where agent_id = %s and ai_call_id is not null and started_at >= %s and started_at < %s
"""

_LAST_DIGEST = """
select facts_digest from agent_runs
 where agent_id = %s and facts_digest is not null
 order by started_at desc limit 1
"""

_PAUSE = "select app.pause_agent(%s, %s, %s) as paused"


@dataclass(slots=True)
class _Pending:
    agent_id: str
    user_id: str
    trigger: str
    started_at: datetime
    slot_key: str | None
    actions: list[ActionRecord] = field(default_factory=list)
    event_card: dict[str, Any] | None = None


class PgRunStore:
    def __init__(self, db: AgentDb, user_id: str) -> None:
        self._db, self._user = db, user_id
        self._claimed: set[str] = set()
        self._pending: dict[str, _Pending] = {}
        self._calls: list[tuple[str, tuple[str, ...], datetime]] = []

    # ---- slots and runs ---------------------------------------------------
    def claim_slot(self, slot_key: str) -> bool:
        if slot_key in self._claimed:
            return False
        if self._db.one(_SLOT_TAKEN, (slot_key,), user_id=self._user) is not None:
            self._claimed.add(slot_key)
            return False
        self._claimed.add(slot_key)
        return True

    def open_run(
        self,
        agent_id: str,
        user_id: str,
        trigger: str,
        started_at: datetime,
        slot_key: str | None = None,
    ) -> str:
        if user_id != self._user:
            raise PermissionError("this store is scoped to one user")
        run_id = str(uuid4())
        self._pending[run_id] = _Pending(agent_id, user_id, trigger, started_at, slot_key)
        return run_id

    def add_action(self, action: ActionRecord) -> None:
        self._pending[action.run_id].actions.append(action)

    def save_event_card(self, run_id: str, card: dict[str, Any]) -> None:
        self._pending[run_id].event_card = card

    def finish_run(
        self,
        run_id: str,
        outcome: str,
        facts_digest: bytes | None,
        ai_call_id: str | None,
        finished_at: datetime,
    ) -> None:
        run = self._pending.pop(run_id)
        try:
            with self._db.tx(self._user) as conn:
                conn.execute(
                    _RUN,
                    (
                        run_id,
                        run.agent_id,
                        run.user_id,
                        run.trigger,
                        run.started_at,
                        finished_at,
                        facts_digest,
                        outcome,
                        ai_call_id,
                        run.slot_key,
                    ),
                )
                for a in run.actions:
                    conn.execute(
                        _ACTION,
                        (
                            run_id,
                            run.user_id,
                            a.kind,
                            a.trade_card_id,
                            a.reason_code,
                            a.reason_text,
                        ),
                    )
                card = run.event_card
                if card is not None:
                    # The outcomes are model-written words, stored to be shown and
                    # never read back: nothing in this service selects event_cards.
                    rest = {
                        k: card[k]
                        for k in (
                            "slot",
                            "event_ts",
                            "instruments",
                            "no_positions",
                            "own_trades",
                            "wallet",
                            "show_at",
                        )
                        if k in card
                    }
                    conn.execute(
                        _EVENT_CARD,
                        (
                            run.user_id,
                            run_id,
                            card["event_id"],
                            json.dumps(card.get("outcomes", [])),
                            json.dumps(card.get("position_impacts", [])),
                            json.dumps({"by_instrument": card.get("history", {}), **rest}),
                            bool(card.get("pushed", False)),
                        ),
                    )
        except psycopg.errors.UniqueViolation:
            log.warning("agent.slot_already_run", run_id=run_id, slot_key=run.slot_key)

    # ---- counts, times and digests ---------------------------------------
    def model_calls_today(self, agent_id: str, day: date) -> int:
        start, end = trading_day_bounds(day)
        row = self._db.one(_CALLS_TODAY, (agent_id, start, end), user_id=self._user)
        stored = int(row["n"]) if row else 0
        unfinished = sum(1 for a, _, at in self._calls if a == agent_id and start <= at < end)
        return max(stored, unfinished)

    def last_call_at(self, agent_id: str, symbol: str) -> datetime | None:
        times = [at for a, syms, at in self._calls if a == agent_id and symbol in syms]
        return max(times) if times else None

    def note_call(self, agent_id: str, symbols: list[str], at: datetime) -> None:
        self._calls.append((agent_id, tuple(symbols), at))

    def last_digest(self, agent_id: str) -> bytes | None:
        row = self._db.one(_LAST_DIGEST, (agent_id,), user_id=self._user)
        return None if row is None else bytes(row["facts_digest"])

    # ---- pause ---------------------------------------------------------------
    def pause_agent(self, agent_id: str, until: datetime, reason: str) -> None:
        self._db.one(_PAUSE, (agent_id, until, reason), user_id=self._user)
