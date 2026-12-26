"""``CostLedger`` over ``ai_costs``: read as the agent, written as the system.

D4's cap is read from ``ai_costs``, so a process that can rewrite its own row can
spend past its own cap. Migration 0028 therefore gives ``fortitude_agent`` SELECT
on ``ai_costs`` and nothing more, the same reasoning as 0013's
``risk_checks_pre_send_is_system_only``. The gateway's per-call upsert runs as
``fortitude_system`` instead, and this module is split to match:

* ``PgCostReader`` (agent connection): ``spent_on`` and ``spent_between``. Own
  rows only, by the ``ai_costs_owner`` policy.
* ``SystemCostWriter`` (system connection): the one upsert, and nothing else. It
  is the only code in the service that opens a system connection.

``PgCostLedger`` joins them behind the ``CostLedger`` port. If no system
connection is configured the ledger is not built at all (``wiring``), because a
ledger that cannot write would let the cap read zero forever.
"""

from __future__ import annotations

from datetime import date

from fortitude_agent.store.db import AgentDb

_SPENT_ON = "select cost_paise from ai_costs where user_id = %s and day = %s"
_SPENT_BETWEEN = """
select coalesce(sum(cost_paise), 0) as total
  from ai_costs where user_id = %s and day >= %s and day <= %s
"""
_UPSERT = """
insert into ai_costs (user_id, day, cost_paise, calls) values (%s, %s, %s, 1)
on conflict (user_id, day)
do update set cost_paise = ai_costs.cost_paise + excluded.cost_paise,
              calls = ai_costs.calls + 1
"""


class PgCostReader:
    def __init__(self, db: AgentDb) -> None:
        self._db = db

    def spent_on(self, user_id: str, day: date) -> int:
        row = self._db.one(_SPENT_ON, (user_id, day), user_id=user_id)
        return int(row["cost_paise"]) if row else 0

    def spent_between(self, user_id: str, first: date, last: date) -> int:
        row = self._db.one(_SPENT_BETWEEN, (user_id, first, last), user_id=user_id)
        return int(row["total"]) if row else 0


class SystemCostWriter:
    """Connects as ``fortitude_system``. Add nothing to this class."""

    def __init__(self, system_db: AgentDb) -> None:
        self._db = system_db

    def add(self, user_id: str, day: date, paise: int) -> None:
        with self._db.tx() as conn:
            conn.execute(_UPSERT, (user_id, day, paise))


class PgCostLedger:
    def __init__(self, reader: PgCostReader, writer: SystemCostWriter) -> None:
        self._reader, self._writer = reader, writer

    def spent_on(self, user_id: str, day: date) -> int:
        return self._reader.spent_on(user_id, day)

    def spent_between(self, user_id: str, first: date, last: date) -> int:
        return self._reader.spent_between(user_id, first, last)

    def add(self, user_id: str, day: date, paise: int) -> None:
        self._writer.add(user_id, day, paise)
