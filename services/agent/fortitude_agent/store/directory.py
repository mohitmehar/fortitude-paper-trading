"""Which agents a user has, with their signed mandate. Read-only.

``agents`` and ``mandates`` are written by the api (a slide signs a mandate; the
agent role has SELECT only), so this is the one place the service learns what it
is allowed to do. The mandate body is validated again here against ``MandateBody``
on every load. A body that no longer validates yields an agent with no mandate,
which the runner reads as "the mandate is not signed yet" and refuses to act on:
the fail-closed direction.

The agent role sees only the user whose scope is set, so this cannot list every
user's agents. *Which users to run* has to come from outside (a job, or config);
that is deliberately not solved by giving this role a wider read.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from fortitude_agent.approval import ApprovalState
from fortitude_agent.mandate import MandateRecord
from fortitude_agent.runner import AgentRecord
from fortitude_agent.schemas import MandateBody
from fortitude_agent.store.db import AgentDb

_AGENTS = """
select a.id::text as id, a.status, a.approval_state, a.earned_automatic_at,
       a.paper_started_at, a.current_mandate_id::text as mandate_id,
       (select count(*) from trade_cards c
         where c.owner_kind = 'agent' and c.owner_id = a.id
           and c.approval_kind = 'tap') as confirmed_trades
  from agents a
 where a.status in ('paper', 'live_confirm', 'live_auto', 'paused', 'stopped', 'expired')
 order by a.created_at
"""

_MANDATE = """
select id::text as id, agent_id::text as agent_id, version, body, status, signed_at,
       signed_via, supersedes_id::text as supersedes_id, expires_at
  from mandates where id = %s
"""


class PgAgentDirectory:
    def __init__(self, db: AgentDb) -> None:
        self._db = db

    def agents_for(self, user_id: str) -> list[AgentRecord]:
        out: list[AgentRecord] = []
        for a in self._db.all(_AGENTS, user_id=user_id):
            mandate = self._mandate(user_id, a["mandate_id"])
            out.append(
                AgentRecord(
                    id=a["id"],
                    user_id=user_id,
                    status=a["status"],
                    mandate=mandate,
                    approval=ApprovalState(
                        state=a["approval_state"],
                        confirmed_trades=int(a["confirmed_trades"]),
                        clean_since=a["paper_started_at"],
                        earned_automatic_at=a["earned_automatic_at"],
                        stopped=a["status"] == "stopped",
                    ),
                )
            )
        return out

    def _mandate(self, user_id: str, mandate_id: str | None) -> MandateRecord | None:
        if mandate_id is None:
            return None
        row: dict[str, Any] | None = self._db.one(_MANDATE, (mandate_id,), user_id=user_id)
        if row is None:
            return None
        try:
            body = MandateBody.model_validate(row["body"])
        except ValidationError:
            return None
        return MandateRecord(
            id=row["id"],
            user_id=user_id,
            agent_id=row["agent_id"],
            version=int(row["version"]),
            body=body,
            status=row["status"],
            signed_at=row["signed_at"],
            signed_via=row["signed_via"],
            supersedes_id=row["supersedes_id"],
            expires_at=row["expires_at"],
        )
