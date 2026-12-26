"""Events, alerts and audit rows: everything the agent says about itself.

All three are inserts. The agent role may insert ``audit_events`` and ``events``
and read back its own rows; it has no grant on ``alerts``, so an alert from this
service is recorded as an ``alert.raised`` audit row, which is what the
notifier-side reader can pick up. (If the owner later grants ``insert`` on
``alerts``, this is the one place to add the second write.)
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import structlog

from fortitude_agent.store.db import AgentDb, Conn
from fortitude_core.audit import canonical_payload

log = structlog.get_logger()

_AUDIT = """
insert into audit_events
  (user_id, actor_kind, actor_id, action, subject_kind, subject_id, inputs, payload_hash)
values (%s, 'agent', 'fortitude_agent', %s, %s, %s, %s::jsonb, %s)
"""

_EVENT = """
insert into events (user_id, name, mode, stated_preference, props)
select %s, %s, 'agent', coalesce(p.decide_modes, '{}'), %s::jsonb
  from (select 1) as one
  left join user_preferences p on p.user_id = %s
"""

_ALERT_SEEN = (
    "select 1 from audit_events where action = 'alert.raised' and inputs ->> 'key' = %s limit 1"
)


def insert_audit(
    conn: Conn,
    *,
    user_id: str | None,
    action: str,
    subject_kind: str,
    subject_id: str,
    inputs: dict[str, Any],
    payload_bytes: bytes,
) -> None:
    """One ``audit_events`` row in the caller's transaction. Hash only, as the core writer does."""
    conn.execute(
        _AUDIT,
        (
            user_id,
            action,
            subject_kind,
            subject_id,
            canonical_payload(inputs).decode("utf-8"),
            hashlib.sha256(payload_bytes).digest(),
        ),
    )


def insert_event(conn: Conn, *, user_id: str, name: str, props: dict[str, Any]) -> None:
    conn.execute(_EVENT, (user_id, name, canonical_payload(props).decode("utf-8"), user_id))


class PgEventSink:
    """``EventSink`` for one user. Failure to record an event never stops the loop."""

    def __init__(self, db: AgentDb, user_id: str) -> None:
        self._db, self._user = db, user_id

    def emit(self, name: str, payload: dict[str, Any]) -> None:
        try:
            with self._db.tx(self._user) as conn:
                insert_event(conn, user_id=self._user, name=name, props=payload)
        except Exception:
            log.warning("agent.event_not_recorded", name=name, exc_info=True)


class PgAlertSink:
    """``AlertSink``: dedupes on ``key``, then writes an ``alert.raised`` audit row."""

    def __init__(self, db: AgentDb) -> None:
        self._db = db
        self._seen: set[str] = set()

    def notify(self, kind: str, user_id: str | None, key: str, text: str) -> None:
        if key in self._seen:
            return
        self._seen.add(key)
        try:
            with self._db.tx(user_id) as conn:
                if user_id is not None and conn.execute(_ALERT_SEEN, (key,)).fetchone():
                    return
                insert_audit(
                    conn,
                    user_id=user_id,
                    action="alert.raised",
                    subject_kind=kind,
                    subject_id=key,
                    inputs={"key": key, "kind": kind, "text": text},
                    payload_bytes=json.dumps({"kind": kind, "text": text}).encode("utf-8"),
                )
        except Exception:
            log.warning("agent.alert_not_recorded", kind=kind, exc_info=True)


__all__ = ["PgAlertSink", "PgEventSink", "insert_audit", "insert_event"]
