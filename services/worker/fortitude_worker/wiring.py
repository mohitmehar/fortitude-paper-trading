"""Build the production ``Deps`` for a worker process. Nothing here runs a job.

The worker connects as ``fortitude_system`` only (``Settings.database_url()`` for
service ``worker``). Module 6's two jobs are the exception in what they need: the
api's code opens per-user transactions through the app role, so their context is
built from the api's own configuration with ``SERVICE_NAME=api``, which requires
``DATABASE_URL_APP`` and ``OTP_PEPPER`` in the worker's environment too. Those
two jobs skip, with that sentence as the reason, when the environment lacks them.

``news_classifier`` is the model-gateway screen (``research.gateway.GatewayClassifier``)
when a model is reachable - in production through the agent's loopback bridge
(``MODEL_BRIDGE_TOKEN``; the worker holds no key), on a laptop through
``ANTHROPIC_API_KEY`` - and ``None`` otherwise; with none, ``news_fetch`` skips
instead of quarantining every headline.
"""

from __future__ import annotations

import os
from typing import Any

from fortitude_core.config import Settings
from fortitude_core.db import get_engine
from fortitude_core.timeutil import utc_now
from fortitude_worker.news.fetch import HttpFetcher
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.runner import Deps, JobSkipped
from fortitude_worker.scanner.fetch import HttpPublicFetcher


def _api_ctx_factory() -> Any:
    """Return a callable that builds the api ``Ctx`` the first time it is called."""
    cache: list[Any] = []

    def build() -> Any:
        if cache:
            return cache[0]
        from fortitude_api.config import load_api_config
        from fortitude_api.context import Ctx
        from fortitude_api.store_pg import PgStore
        from fortitude_api.transports import SmtpMailer, UnavailableSms, WebPushSender
        from fortitude_api.wallet import NullWallet
        from fortitude_core.config import ConfigError

        env = {**os.environ, "SERVICE_NAME": "api"}
        try:
            config = load_api_config(env)
        except ConfigError as error:
            raise JobSkipped(f"the api configuration is not available here: {error}") from error
        settings = config.settings
        app_engine = get_engine(settings.database_url())
        # The worker is not given the admin login (infra/box/env-allowlist.yml), and
        # no job here needs it: they use the system and trader roles. The store
        # refuses `admin()` without it rather than borrowing another role.
        admin_url = settings.database_url_admin
        system_url = settings.database_url_system
        ctx = Ctx(
            config=config,
            store=PgStore(
                app_engine,
                get_engine(admin_url) if admin_url else None,
                get_engine(system_url) if system_url else None,
            ),
            mailer=SmtpMailer(config),
            sms=UnavailableSms(),
            push=WebPushSender(config),
            wallet=NullWallet(),
            clock=utc_now,
        )
        cache.append(ctx)
        return ctx

    return build


def _news_classifier() -> Any:
    """The headline screen's model step, or ``None`` when there is no key (the job then skips)."""
    from fortitude_worker.research.gateway import GatewayClassifier
    from fortitude_worker.research.provider import build_gateway_context

    ctx = build_gateway_context(task="screen_headline")
    return None if ctx is None else GatewayClassifier(ctx)


def build_deps(settings: Settings) -> Deps:
    cfg = ResearchConfig.from_env()
    contact = cfg.sec_contact or "ops"
    http = HttpFetcher(user_agent=f"fortitude-research/1 (contact: {contact})")
    return Deps(
        clock=utc_now,
        engine=get_engine(settings.database_url()),
        news_fetcher=http,
        news_classifier=_news_classifier(),
        sec_fetcher=http,
        scan_fetcher=HttpPublicFetcher(),
        api_ctx=_api_ctx_factory(),
        extras={"settings": settings},
    )
