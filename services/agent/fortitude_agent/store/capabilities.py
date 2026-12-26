"""Is the schema the adapters were written against actually there?

Migrations 0021-0028 gave the agent its schema: ``event_cards``,
``wallet_signals``, the mandate and pause columns on ``agents``, the widened
``agent_runs.trigger_kind`` with a unique ``slot_key``, ``trade_cards.invalidation``
and ``app.pause_agent()``. The adapters use all of it directly; there are no
fallback paths for a database that predates them.

What this module does is say so plainly. ``missing(db)`` lists what is absent, the
service refuses to start on a non-empty list, and the Postgres tests skip on one.
It only reads the catalogue and creates nothing.
"""

from __future__ import annotations

from fortitude_agent.store.db import AgentDb

_PROBE = """
select
  to_regclass('public.event_cards') is not null                       as event_cards,
  to_regclass('public.wallet_signals') is not null                    as wallet_signals,
  exists (select 1 from information_schema.columns
           where table_schema = 'public' and table_name = 'agent_runs'
             and column_name = 'slot_key')                            as agent_runs_slot_key,
  exists (select 1 from information_schema.columns
           where table_schema = 'public' and table_name = 'trade_cards'
             and column_name = 'invalidation')                        as trade_cards_invalidation,
  exists (select 1 from information_schema.columns
           where table_schema = 'public' and table_name = 'calendar_events'
             and column_name = 'result')                              as calendar_events_result,
  (select count(*) = 5 from information_schema.columns
    where table_schema = 'public' and table_name = 'agents'
      and column_name in ('event_types', 'instruments', 'approval_state',
                          'paused_until', 'pause_reason'))            as agents_columns,
  to_regprocedure('app.pause_agent(uuid,timestamptz,text)') is not null as app_pause_agent
"""


def missing(db: AgentDb) -> list[str]:
    """Names of the pieces of the 0028 schema this database does not have."""
    row = db.one(_PROBE, ())
    if row is None:  # pragma: no cover - a SELECT with no FROM always returns a row
        return ["everything"]
    return [name for name, present in row.items() if not present]
