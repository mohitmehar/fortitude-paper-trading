"""The consumer: claim, run the handler for the job's kind, complete or fail it.

A handler is ``async def handler(job, deps) -> None``. It signals with
exceptions, nothing else:

* returns normally  -> ``done``
* ``JobSkipped``    -> ``done``, with the reason in ``last_error`` (a capability
  the schema does not have yet, a switch that is off). Not a failure, not retried.
* ``PermanentJobError`` -> ``dead`` at once (a payload that can never work).
* anything else     -> retried with backoff until ``max_attempts``, then ``dead``.

Nothing in this module, or in a handler registered from it, may reach the order
engine: the worker has no path to an order (CLAUDE.md rule 3 and the
``only-engine-execution-places-orders`` contract).
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from os import getpid
from typing import Any, Final

import structlog

from fortitude_worker.queue import Job, JobQueue
from fortitude_worker.schedule import Scheduler

__all__ = [
    "Deps",
    "Handler",
    "JobSkipped",
    "PermanentJobError",
    "Registry",
    "Worker",
    "default_worker_id",
]

_log = structlog.get_logger()

Clock = Callable[[], datetime]
Handler = Callable[[Job, "Deps"], Awaitable[None]]

#: (Assumption) a handler that has not finished in 10 minutes has lost its lock.
LOCK_TIMEOUT: Final = timedelta(minutes=10)


class JobSkipped(Exception):
    """The job has nothing to do right now. Completes the job, with the reason."""


class PermanentJobError(Exception):
    """This job can never succeed; do not retry it."""


@dataclass
class Deps:
    """Everything a handler may use. Built once per process in ``wiring``.

    Fields are factories where building the thing opens a connection or needs
    configuration, so a test constructs only what its job touches.
    """

    clock: Clock
    engine: Any = None  # AsyncEngine as fortitude_system
    news_fetcher: Any = None  # news.fetch.Fetcher
    news_classifier: Any = None  # news.screen.Classifier; None means "not configured"
    sec_fetcher: Any = None
    scan_fetcher: Any = None  # scanner.fetch.Fetcher
    api_ctx: Callable[[], Any] | None = None  # fortitude_api Ctx, for Module 6's jobs
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    extras: dict[str, Any] = field(default_factory=dict)

    def need(self, name: str) -> Any:
        value = getattr(self, name)
        if value is None:
            raise JobSkipped(f"{name} is not configured in this process")
        return value


@dataclass
class Registry:
    handlers: dict[str, Handler] = field(default_factory=dict)
    timeouts: dict[str, timedelta] = field(default_factory=dict)

    def register(self, kind: str, handler: Handler, *, timeout: timedelta | None = None) -> None:
        if kind in self.handlers:
            raise ValueError(f"job kind {kind!r} is registered twice")
        self.handlers[kind] = handler
        if timeout is not None:
            self.timeouts[kind] = timeout

    def kinds(self) -> list[str]:
        return sorted(self.handlers)


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{getpid()}"


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        registry: Registry,
        deps: Deps,
        *,
        queues: Sequence[str],
        worker_id: str | None = None,
        concurrency: int = 4,
        lock_timeout: timedelta = LOCK_TIMEOUT,
        scheduler: Scheduler | None = None,
    ) -> None:
        self._queue = queue
        self._registry = registry
        self._deps = deps
        self.queues = list(queues)
        self.worker_id = worker_id or default_worker_id()
        self._concurrency = concurrency
        self._lock_timeout = lock_timeout
        self._scheduler = scheduler

    async def run_once(self) -> int:
        """One pass: reap, schedule, claim up to ``concurrency`` jobs, run them."""
        now = self._deps.clock()
        for job_id, status in await self._queue.reap(now=now, lock_timeout=self._lock_timeout):
            _log.warning("worker.reaped", job_id=job_id, now_status=status)
        if self._scheduler is not None:
            for key in await self._scheduler.tick(now, self.queues):
                _log.info("worker.scheduled", key=key)
        jobs = await self._queue.claim(
            self.queues, self.worker_id, now=self._deps.clock(), limit=self._concurrency
        )
        if jobs:
            await asyncio.gather(*(self._run(job) for job in jobs))
        return len(jobs)

    async def _run(self, job: Job) -> None:
        handler = self._registry.handlers.get(job.kind)
        if handler is None:
            await self._queue.fail(
                job, f"no handler for kind {job.kind!r}", now=self._deps.clock(), permanent=True
            )
            return
        limit = self._registry.timeouts.get(job.kind, self._lock_timeout - timedelta(minutes=1))
        try:
            async with asyncio.timeout(limit.total_seconds()):
                await handler(job, self._deps)
        except JobSkipped as skip:
            _log.info("worker.skipped", job_id=job.id, kind=job.kind, reason=str(skip))
            await self._queue.complete(job, now=self._deps.clock(), note=f"skipped: {skip}")
        except PermanentJobError as error:
            await self._queue.fail(job, str(error), now=self._deps.clock(), permanent=True)
        except Exception as error:  # a handler may fail any way it likes
            _log.warning("worker.failed", job_id=job.id, kind=job.kind, error=repr(error))
            await self._queue.fail(job, f"{type(error).__name__}: {error}", now=self._deps.clock())
        else:
            if not await self._queue.complete(job, now=self._deps.clock()):
                _log.warning("worker.lock_lost", job_id=job.id, kind=job.kind)

    async def serve(self, stop: asyncio.Event, poll_seconds: float = 2.0) -> None:
        """Loop until ``stop`` is set, keeping up to ``concurrency`` jobs running.

        A slot is refilled as soon as its job ends. It used to claim a batch and
        wait for all of it, so one ten-minute rule backtest held news, candles
        and everything else behind it (system review, finding 7). Sleeps only
        when nothing could be claimed; a job finishing wakes it early. On stop,
        the jobs already running are finished, never abandoned mid-write.
        """
        _log.info(
            "worker.started", queues=self.queues, id=self.worker_id, kinds=self._registry.kinds()
        )
        running: set[asyncio.Task[None]] = set()
        while not stop.is_set():
            claimed = 0
            try:
                claimed = await self._fill(running)
            except Exception as error:  # the database going away must not end the loop
                _log.error("worker.loop_error", error=repr(error))
            if claimed == 0 or len(running) >= self._concurrency:
                stopped = asyncio.ensure_future(stop.wait())
                await asyncio.wait(
                    {stopped, *running}, timeout=poll_seconds, return_when=asyncio.FIRST_COMPLETED
                )
                stopped.cancel()
            running = {t for t in running if not t.done()}
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        _log.info("worker.stopped", id=self.worker_id)

    async def _fill(self, running: set[asyncio.Task[None]]) -> int:
        """Reap, schedule, and claim jobs for the free slots. How many were claimed."""
        now = self._deps.clock()
        for job_id, status in await self._queue.reap(now=now, lock_timeout=self._lock_timeout):
            _log.warning("worker.reaped", job_id=job_id, now_status=status)
        if self._scheduler is not None:
            for key in await self._scheduler.tick(now, self.queues):
                _log.info("worker.scheduled", key=key)
        free = self._concurrency - sum(1 for t in running if not t.done())
        if free <= 0:
            return 0
        jobs = await self._queue.claim(
            self.queues, self.worker_id, now=self._deps.clock(), limit=free
        )
        for job in jobs:
            running.add(asyncio.create_task(self._run(job), name=f"job:{job.kind}"))
        return len(jobs)


def utc_now() -> datetime:
    return datetime.now(UTC)
