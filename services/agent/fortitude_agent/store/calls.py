"""``CallRecorder``: one ``ai_calls`` row per model call. Write-only.

There is no ``select`` in this module, and that is the point of it being its own
file. ``ai_calls.output`` is the model's reply, kept for audit and nothing else
(rule 3); the only thing the agent ever needs back from this table is the new
row's id, which ``returning`` gives it. The spend figure the cap is read from
comes from ``ai_costs``, not from here (``spend.py``).
"""

from __future__ import annotations

import json

from fortitude_agent.ports import CallRecord
from fortitude_agent.store.db import AgentDb

_INSERT = """
insert into ai_calls
  (user_id, task, prompt_version, model, tier, input_tokens, output_tokens,
   cache_read_tokens, cost_usd, cost_paise, latency_ms, outcome, schema_name,
   request_digest, output)
values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
returning id::text as id
"""


class PgCallRecorder:
    def __init__(self, db: AgentDb) -> None:
        self._db = db

    def record(self, call: CallRecord) -> str:
        row = self._db.one(
            _INSERT,
            (
                call.user_id,
                call.task,
                call.prompt_version,
                call.model,
                call.tier,
                call.input_tokens,
                call.output_tokens,
                call.cache_read_tokens,
                call.cost_usd,
                call.cost_paise,
                call.latency_ms,
                call.outcome,
                call.schema_name,
                call.request_digest,
                None if call.output is None else json.dumps(call.output, default=str),
            ),
            user_id=call.user_id,
        )
        assert row is not None  # INSERT ... RETURNING
        return str(row["id"])
