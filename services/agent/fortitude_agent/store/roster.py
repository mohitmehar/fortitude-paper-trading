"""Which users have an agent worth running. The system role's second and last job here.

``fortitude_agent`` sees only the user whose scope is set, so it cannot list who
to run. This reader connects as ``fortitude_system`` (``DATABASE_URL_SYSTEM``),
reads ``agents`` and nothing else, and returns user ids and counts. It hands over
an id and stops: everything after it (the directory, the market, the run, the
cards) runs on the agent connection with that id as its scope. It never reads
``agent_runs``, ``agent_actions`` or ``ai_calls``, and it carries no text.

Together with the cost writer in ``spend`` this is every statement the service
runs as the system role. Add nothing to this class.
"""

from __future__ import annotations

from fortitude_agent.ports import RosterReading
from fortitude_agent.store.db import AgentDb

_ROSTER = """
select user_id::text as user_id,
       count(*) filter (where status in ('paper', 'live_confirm', 'live_auto')) as active,
       count(*) filter (where status = 'paused') as paused
  from agents
 group by user_id
 order by user_id
"""


class SystemRoster:
    def __init__(self, system_db: AgentDb) -> None:
        self._db = system_db

    def read(self) -> RosterReading:
        rows = self._db.all(_ROSTER, ())
        return RosterReading(
            user_ids=tuple(r["user_id"] for r in rows if int(r["active"]) > 0),
            paused_agents=sum(int(r["paused"]) for r in rows),
        )
