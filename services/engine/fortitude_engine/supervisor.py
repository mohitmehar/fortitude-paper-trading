"""Run the engine's long-lived jobs so that each can fail without the others.

The engine used to be a health check. What it has to be is a handful of loops
that never stop: prices in, books in, stops watched, positions reconciled. A
supervisor's one promise is *isolation*: an exception in the reconciler is
logged with its reason and that loop is restarted after a backoff, while the
stop watcher and the price feed carry on untouched. Nothing here knows what a
component does.

**A component that returns is a component that died.** Every body is a loop
that runs until ``stop`` is set, so a clean return while ``stop`` is clear is
treated like a crash (logged, restarted) rather than quietly forgotten.

**Backoff resets after a healthy run.** A loop that has been up for a minute and
then fails once restarts almost at once; one that fails on start-up every time
backs off to the cap (default 60 s) instead of spinning on the venue's API.

Rule 11 shape: the supervisor never decides anything about trading. It does not
gate a stop on the health of the price feed, and it does not pause the stop
watcher because the reconciler is down.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final, Literal

import structlog

__all__ = ["Component", "ComponentStatus", "Supervisor", "current", "set_current"]

log = structlog.get_logger(__name__)

State = Literal["starting", "running", "backing_off", "stopped"]

#: A body that has run this long counts as having been healthy.
HEALTHY_AFTER_SECONDS: Final = 60.0


@dataclass(frozen=True, slots=True)
class Component:
    """One named loop. ``run`` returns only when ``stop`` is set."""

    name: str
    run: Callable[[asyncio.Event], Awaitable[None]]
    #: Cap on this component's restart delay; ``None`` uses the supervisor's.
    #: The stop watcher sets a short one: a stop that cannot fire for a minute
    #: because its loop is backing off is not a stop.
    max_backoff: float | None = None


@dataclass(slots=True)
class ComponentStatus:
    name: str
    state: State = "starting"
    restarts: int = 0
    started_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    history: list[str] = field(default_factory=list)


class Supervisor:
    def __init__(
        self,
        components: list[Component],
        *,
        min_backoff: float = 1.0,
        max_backoff: float = 60.0,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        names = [c.name for c in components]
        if len(set(names)) != len(names):
            raise ValueError(f"component names must be unique: {names}")
        self.components = components
        self.status: dict[str, ComponentStatus] = {
            c.name: ComponentStatus(c.name) for c in components
        }
        self._min = min_backoff
        self._max = max_backoff
        self._sleep = sleep

    async def run(self, stop: asyncio.Event) -> None:
        """Start every component and wait for ``stop``. Never raises for a component."""
        tasks = [
            asyncio.create_task(self._keep(c, stop), name=f"supervised:{c.name}")
            for c in self.components
        ]
        try:
            await stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for status in self.status.values():
                status.state = "stopped"

    def healthy(self) -> dict[str, bool]:
        return {name: s.state == "running" for name, s in self.status.items()}

    async def _keep(self, component: Component, stop: asyncio.Event) -> None:
        status = self.status[component.name]
        delay = self._min
        while not stop.is_set():
            began = time.monotonic()
            status.state = "running"
            status.started_at = datetime.now(UTC)
            reason: str
            try:
                await component.run(stop)
                if stop.is_set():
                    return
                reason = "returned while the engine was still running"
            except asyncio.CancelledError:
                raise
            except Exception as error:
                reason = f"{type(error).__name__}: {error}"
                log.error(
                    "supervisor.component_failed",
                    component=component.name,
                    reason=reason,
                    traceback=traceback.format_exc(limit=6),
                )
            else:
                log.error("supervisor.component_returned", component=component.name, reason=reason)

            status.state = "backing_off"
            status.restarts += 1
            status.last_error = reason
            status.last_error_at = datetime.now(UTC)
            status.history = [*status.history[-4:], reason]
            if time.monotonic() - began >= HEALTHY_AFTER_SECONDS:
                delay = self._min
            wait = delay * (0.8 + 0.4 * random.random())  # noqa: S311 - jitter, not security
            log.warning(
                "supervisor.component_restarting",
                component=component.name,
                in_seconds=round(wait, 1),
                restarts=status.restarts,
            )
            delay = min(component.max_backoff or self._max, delay * 2)
            if self._sleep is not None:
                await self._sleep(wait)
            else:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=wait)


_current: Supervisor | None = None


def set_current(supervisor: Supervisor | None) -> None:
    """Make the running supervisor visible to ``/readyz`` in this process."""
    global _current
    _current = supervisor


def current() -> Supervisor | None:
    return _current
