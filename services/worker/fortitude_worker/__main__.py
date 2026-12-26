"""Start a queue consumer.

    python -m fortitude_worker --queues default,ingest,backtest,evals
    python -m fortitude_worker --queues notify          # the notifier unit

The loop is ``fortitude_worker.runner.Worker``; what runs and when is in
``fortitude_worker.jobs.registry``. A process offers a schedule only if it
consumes that schedule's queue, so the notifier unit schedules nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import signal
import sys

import structlog

from fortitude_core.config import ConfigError, Settings, load_settings
from fortitude_core.db import use_selector_event_loop
from fortitude_core.logging import configure_logging

log = structlog.get_logger()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="fortitude_worker")
    parser.add_argument(
        "--queues",
        default=os.environ.get("WORKER_QUEUES", "default,ingest,backtest,evals"),
        help="Comma-separated queue names this process consumes.",
    )
    return parser.parse_args(argv)


async def run(queues: list[str], settings: Settings) -> None:
    """Consume the named queues until stopped, offering due schedules as it goes."""
    from fortitude_core.db import dispose_engines
    from fortitude_worker.jobs.registry import SIGNALS_QUEUE, build_registry, schedules_for
    from fortitude_worker.queue import PgQueue
    from fortitude_worker.runner import Worker, default_worker_id
    from fortitude_worker.schedule import Scheduler
    from fortitude_worker.wiring import build_deps

    deps = build_deps(settings)
    queue = PgQueue(deps.engine)
    worker = Worker(
        queue,
        build_registry(),
        deps,
        queues=queues,
        scheduler=Scheduler(queue, schedules_for(settings)),
    )
    workers = [worker]
    if settings.strategy_runs_enabled and SIGNALS_QUEUE not in queues:
        # A slot of its own, so nothing on the other queues can hold back a
        # strategy's exit (ADR 0015).
        workers.append(
            Worker(
                queue,
                build_registry(),
                deps,
                queues=[SIGNALS_QUEUE],
                worker_id=f"{default_worker_id()}:signals",
                concurrency=1,
                scheduler=Scheduler(queue, schedules_for(settings)),
            )
        )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        # Windows' selector loop cannot do this; there Ctrl-C arrives as
        # KeyboardInterrupt (handled in main) and dev.mjs ends the process tree.
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop.set)
    try:
        await asyncio.gather(*(w.serve(stop) for w in workers))
    finally:
        await dispose_engines()


def main(argv: list[str] | None = None) -> None:
    # Before anything opens a connection (see fortitude_core.db).
    use_selector_event_loop()

    args = parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as error:
        print(f"fortitude-worker: refusing to start: {error}", file=sys.stderr)  # noqa: T201
        raise SystemExit(78) from error  # EX_CONFIG

    configure_logging(
        service=settings.service_name,
        env=settings.fortitude_env,
        git_sha=settings.git_sha,
        level=settings.log_level,
        fmt="console" if settings.log_format == "console" else "json",
    )
    queues = [q.strip() for q in args.queues.split(",") if q.strip()]
    try:
        asyncio.run(run(queues, settings))
    except KeyboardInterrupt:
        log.info("worker.interrupted")


if __name__ == "__main__":
    main()
