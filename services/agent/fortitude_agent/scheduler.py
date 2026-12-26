"""Run slots and their dedupe keys.

Two run slots per event (24 h and 2 h before) and a re-check on every quarter
hour. Each slot has a key; ``RunStore.claim_slot(key)`` returns True once, so a
restart that replays a slot does nothing. An event that moves changes the key
(the time is part of it), which retires the old slots and creates new ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import CalendarEvent, Slot
from fortitude_core.timeutil import IST, to_ist


@dataclass(frozen=True, slots=True)
class PlannedSlot:
    key: str
    run_at: datetime
    kind: Slot
    event_id: str
    planned_event_ts: datetime


def event_slots(agent_id: str, event: CalendarEvent, cfg: AgentConfig) -> list[PlannedSlot]:
    out: list[PlannedSlot] = []
    for hours in cfg.slot_hours:
        kind: Slot = "event_24h" if hours == 24 else "event_2h"
        out.append(
            PlannedSlot(
                key=f"agent:{agent_id}:{event.id}:{int(event.ts.timestamp())}:{kind}",
                run_at=event.ts - timedelta(hours=hours),
                kind=kind,
                event_id=event.id,
                planned_event_ts=event.ts,
            )
        )
    return out


def due(slots: list[PlannedSlot], now: datetime, lateness: timedelta) -> list[PlannedSlot]:
    """Slots whose time has come and which are not hopelessly late (a missed card is moot)."""
    return [s for s in slots if s.run_at <= now < s.run_at + lateness]


def recheck_key(agent_id: str, now: datetime, cfg: AgentConfig) -> str:
    minute = now.minute - now.minute % cfg.recheck_minutes
    floor = now.replace(minute=minute, second=0, microsecond=0)
    return f"agent:{agent_id}:recheck:{floor.isoformat()}"


def is_outdated(slot: PlannedSlot, current: CalendarEvent | None) -> bool:
    """The event was moved or cancelled after this slot was planned."""
    return current is None or current.ts != slot.planned_event_ts


def in_quiet_hours(now: datetime, cfg: AgentConfig) -> bool:
    t = to_ist(now).time()
    if cfg.quiet_start <= cfg.quiet_end:
        return cfg.quiet_start <= t < cfg.quiet_end
    return t >= cfg.quiet_start or t < cfg.quiet_end


def show_at(now: datetime, cfg: AgentConfig) -> datetime:
    """When a card written now should be shown: now, or 07:00 IST if inside quiet hours."""
    if not in_quiet_hours(now, cfg):
        return now
    local = to_ist(now)
    morning = local.replace(
        hour=cfg.quiet_end.hour, minute=cfg.quiet_end.minute, second=0, microsecond=0, tzinfo=IST
    )
    if morning <= local:
        morning += timedelta(days=1)
    return morning
