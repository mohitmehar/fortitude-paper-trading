"""Module 6's scheduled jobs, called from ``services/api``.

The bodies are ``fortitude_api.summary.run_for_everyone`` and
``fortitude_api.alerts.flush_held``. They are imported and called, not copied.
They need an api ``Ctx`` (a store that can open a system connection, the push
sender, a clock), which ``Deps.api_ctx`` builds from ``DATABASE_URL_SYSTEM`` and
the api's own configuration.

* ``summary.run_for_everyone`` at 20:00 IST, for the trading day that contains
  the run (``trading_day(now)``, UTC): the summary is a day-so-far at that hour.
  It is safe to run twice; the api refuses to build a second summary for a day.
* ``alerts.flush_held`` at 07:00 IST. The api's function is per user, so the loop
  over active users is here, using the same system store the summary uses.
* ``alerts.push_unsent_runs`` every 30 seconds while strategy runs are on
  (ADR 0015): the engine writes those alerts and has no push sender of its own.
"""

from __future__ import annotations

from typing import Final

import structlog

from fortitude_api import alerts, summary
from fortitude_core.timeutil import trading_day
from fortitude_worker.queue import Job
from fortitude_worker.runner import Deps

SUMMARY_KIND: Final = "summary_run_for_everyone"
FLUSH_KIND: Final = "alerts_flush_held"
RUN_PUSH_KIND: Final = "alerts_push_runs"

_log = structlog.get_logger()


async def run_summary(job: Job, deps: Deps) -> None:
    ctx = deps.need("api_ctx")()
    built = await summary.run_for_everyone(ctx, trading_day(deps.clock()))
    _log.info("summary.run_for_everyone", built=built)


async def run_flush_held(job: Job, deps: Deps) -> None:
    ctx = deps.need("api_ctx")()
    async with ctx.store.system() as stx:
        user_ids = await stx.active_user_ids()
    released = 0
    for user_id in user_ids:
        async with ctx.store.user(user_id) as tx:
            released += await alerts.flush_held(ctx, tx)
    _log.info("alerts.flush_held", users=len(user_ids), released=released)


async def run_push_runs(job: Job, deps: Deps) -> None:
    ctx = deps.need("api_ctx")()
    since = deps.clock() - alerts.RUN_ALERT_FRESH
    async with ctx.store.system() as stx:
        user_ids = await stx.users_with_unsent_alerts(alerts.RUN_ALERT_KINDS, since)
    for user_id in user_ids:
        async with ctx.store.user(user_id) as tx:
            pushed = await alerts.push_unsent_runs(ctx, tx)
        _log.info("alerts.push_runs", pushed=pushed)
