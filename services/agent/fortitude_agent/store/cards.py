"""``CardStore``: the agent writes trade cards with status ``proposed`` and nothing else.

Three layers say the same thing. ``insert_proposed`` refuses any other status in
Python; the SQL below hard-codes ``'proposed'`` and takes no status parameter at
all; and the database has the restrictive policy ``trade_cards_agent_proposes_only``
from 0013, which the Postgres tests exercise as the real ``fortitude_agent`` role.

Every insert writes its ``card.created`` audit row in the same transaction
(rule 6).

What is read back is a card's *numbers and conditions* (prices, stop distance,
the "wrong if" rule, expiry), never its thesis or the case for and against. That
is why ``open_cards`` selects named columns and a few ``body`` fields rather than
``body``.

**Not done here: withdrawing a card.** The agent role has no UPDATE on
``trade_cards`` (0013, by design) and 0028 did not add a function for it.
``withdraw`` therefore cannot change the row. It hides the card from this
process's ``open_cards``, and writes an ``events`` row (``agent.card_withdrawn``)
for whoever does hold the right to cancel it. A card the agent has given up on
stays ``proposed`` in the database until it expires on its own clock. The missing
piece is written up in ``docs/schema-requests/module-9.md``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from fortitude_agent.domain import OpenCard
from fortitude_agent.store.db import AgentDb
from fortitude_agent.store.sinks import insert_audit, insert_event
from fortitude_core.audit import canonical_payload

# 'proposed' is a literal on purpose. There is no status parameter to get wrong.
_INSERT = """
insert into trade_cards
  (user_id, source_kind, source_ref_id, owner_kind, owner_id, env, instrument_id, side,
   body, max_loss_paise, target_gain_paise, funding_per_day_paise, status, expires_at,
   invalidation)
select %s, 'agent', %s, 'agent', %s, 'paper', i.id, %s,
       %s::jsonb, %s, %s, %s, 'proposed', %s, %s::jsonb
  from instruments i
 where i.id = (select id from instruments where symbol = %s and listed
                order by (env = 'live') desc limit 1)
returning id::text as id
"""

_OPEN = """
select c.id::text as id, i.symbol, c.side, c.status, c.created_at, c.expires_at,
       c.body ->> 'reference_price' as reference_price,
       c.body ->> 'stop_price' as stop_price,
       coalesce((c.body ->> 'reduce_only')::boolean, false) as reduce_only,
       c.invalidation
  from trade_cards c join instruments i on i.id = c.instrument_id
 where c.owner_kind = 'agent' and c.owner_id = %s
   and c.status in ('proposed', 'awaiting_approval', 'approved')
 order by c.created_at
"""


class PgCardStore:
    def __init__(self, db: AgentDb, user_id: str) -> None:
        self._db, self._user = db, user_id
        self._withdrawn: set[str] = set()

    def insert_proposed(self, row: dict[str, Any]) -> str:
        if row.get("status") != "proposed":
            raise ValueError("the agent may only insert status 'proposed'")
        if row["user_id"] != self._user:
            raise PermissionError("this store is scoped to one user")
        invalidation = row.get("invalidation")
        with self._db.tx(self._user) as conn:
            found = conn.execute(
                _INSERT,
                (
                    self._user,
                    row.get("source_ref_id"),
                    row["owner_id"],
                    row["side"],
                    json.dumps(row["body"], default=str),
                    row["max_loss_paise"],
                    row.get("target_gain_paise"),
                    row.get("funding_per_day_paise"),
                    row["expires_at"],
                    None if invalidation is None else json.dumps(invalidation, default=str),
                    row["instrument"],
                ),
            ).fetchone()
            if found is None:
                raise LookupError(f"no listed instrument {row['instrument']!r}")
            card_id = str(found["id"])
            insert_audit(
                conn,
                user_id=self._user,
                action="card.created",
                subject_kind="trade_card",
                subject_id=card_id,
                inputs={"agent_id": str(row["owner_id"]), "run_id": str(row.get("source_ref_id"))},
                payload_bytes=canonical_payload(row),
            )
        return card_id

    def open_cards(self, agent_id: str) -> list[OpenCard]:
        out: list[OpenCard] = []
        for r in self._db.all(_OPEN, (agent_id,), user_id=self._user):
            if r["id"] in self._withdrawn:
                continue
            ref = r["reference_price"]
            if ref is None:
                continue  # a card without a reference price is not one the loop can watch
            entry = Decimal(ref)
            stop = r["stop_price"]
            inv = r["invalidation"] or {}
            out.append(
                OpenCard(
                    card_id=r["id"],
                    instrument=r["symbol"],
                    side=r["side"],
                    status=r["status"],
                    created_at=r["created_at"],
                    expires_at=r["expires_at"],
                    entry_price=entry,
                    stop_distance=abs(entry - Decimal(stop)) if stop else Decimal(0),
                    invalidation={k: str(v) for k, v in inv.items()},
                    reduce_only=bool(r["reduce_only"]),
                )
            )
        return out

    def withdraw(self, card_id: str, reason: str) -> None:
        self._withdrawn.add(card_id)
        with self._db.tx(self._user) as conn:
            insert_event(
                conn,
                user_id=self._user,
                name="agent.card_withdrawn",
                props={"card_id": card_id, "reason": reason},
            )
