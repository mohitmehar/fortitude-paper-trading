"""Sessions with nothing open are let go; ones that guard a stop never are (finding 8)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fortitude_engine.trading.service import SESSION_IDLE_SECONDS, TradeService

NOW = datetime(2026, 11, 27, 6, 30, tzinfo=UTC)


class Clock:
    def utc_now(self) -> datetime:
        return NOW


def _session(*, entries: bool = False, idle: float = SESSION_IDLE_SECONDS + 1) -> Any:
    return SimpleNamespace(
        lock=asyncio.Lock(),
        engine=SimpleNamespace(open_entries=lambda: ["entry"] if entries else []),
        last_used=NOW - timedelta(seconds=idle),
    )


async def test_only_idle_sessions_with_nothing_open_are_dropped() -> None:
    svc = TradeService(SimpleNamespace(), env="paper", clock=Clock())
    idle, exposed, resting, recent, busy = (uuid4() for _ in range(5))
    svc.host.sessions.update(
        {
            idle: _session(),
            exposed: _session(),
            resting: _session(entries=True),
            recent: _session(idle=10),
            busy: _session(),
        }
    )
    await svc.host.sessions[busy].lock.acquire()
    assert svc.evict_idle({exposed}) == 1
    assert set(svc.host.sessions) == {exposed, resting, recent, busy}
