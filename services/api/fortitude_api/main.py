"""The api's FastAPI application.

``create_app`` takes a ready ``Ctx`` in tests and builds the real one (Postgres
store, SMTP, web push) from the environment when the service starts. Nothing
connects to anything at import time, so importing this module is safe in CI.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from fortitude_api import __version__
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.pushguard import PushOriginGuard
from fortitude_api.readiness import PgReadiness
from fortitude_api.routes import router, service_error_handler
from fortitude_api.routes_calendar import calendar_router
from fortitude_api.routes_feedback import feedback_router
from fortitude_api.routes_nudges import nudge_router
from fortitude_api.routes_reporting import reporting_router
from fortitude_api.routes_trade import trade_router
from fortitude_api.routes_trader import trader_router
from fortitude_api.timing import RequestTiming


class Healthz(BaseModel):
    ok: bool


class Readyz(BaseModel):
    ok: bool
    checks: dict[str, bool]


def build_real_ctx() -> Ctx:
    """The production wiring. Imported lazily so tests never need a database."""
    from fortitude_api.config import load_api_config
    from fortitude_api.store_pg import PgStore
    from fortitude_api.trade_db import PgTradeDb
    from fortitude_api.transports import SmtpMailer, UnavailableSms, WebPushSender
    from fortitude_api.wallet import TradeWallet
    from fortitude_core.config import ConfigError
    from fortitude_core.db import get_engine
    from fortitude_core.timeutil import utc_now
    from fortitude_engine.trading.livebook import LazyMarketDataBooks
    from fortitude_engine.trading.service import TradeService

    config = load_api_config()
    settings = config.settings
    app_engine = get_engine(settings.database_url())
    admin_url = settings.database_url_admin
    if not admin_url:
        # Never fall back to the app engine. An "admin engine" connected as
        # `fortitude_app` is not one: the admin-only tables deny it, so every
        # /admin screen 500s at its first read instead of failing here, where
        # the cause is legible. CI hit exactly that - the e2e job set APP,
        # SYSTEM and MIGRATOR but not ADMIN, and the health panel died on
        # `permission denied for table service_heartbeats`.
        raise ConfigError(
            "DATABASE_URL_ADMIN is not set; the api cannot serve /admin without "
            "the fortitude_admin role"
        )
    admin_engine = get_engine(admin_url)
    system_url = settings.database_url_system
    system_engine = get_engine(system_url) if system_url else None
    trading = TradeService(
        PgTradeDb(app_engine, system_engine),
        # market_data_env, not delta_env: which host the PRICES come from is
        # a separate question from what enables trading, and conflating them
        # is what pointed the feed at a testnet carrying 17 perpetuals and
        # neither oil nor Tesla.
        env=settings.market_data_env,
        cross_reserve_bps=settings.risk_cross_reserve_bps,
        # A fill is priced on the live book, not the 30-second stored snapshot.
        live_books=LazyMarketDataBooks(settings),
        book_levels=settings.orderbook_snapshot_levels,
        # Off unless the owner sets it. See Q27: whether a count derived from a
        # backup series may reach a screen is a licence question, not ours.
        allow_backup_stop_odds=settings.stop_odds_allow_backup_source,
    )
    from fortitude_api.news_port import build_pg_news

    port = _trading_port(trading, settings.fortitude_env)
    ctx = Ctx(
        config=config,
        store=PgStore(app_engine, admin_engine, system_engine),
        mailer=SmtpMailer(config),
        sms=UnavailableSms(),
        push=WebPushSender(config),
        wallet=TradeWallet(port),
        clock=utc_now,
        trading=port,
        readiness=PgReadiness(
            app_engine,
            max_price_age=timedelta(seconds=config.readyz_max_price_age_seconds),
            clock=utc_now,
            # Only when the engine process watches the stops; in-process, the api does.
            watcher_engine=system_engine if port is not trading else None,
        ),
    )
    if system_engine is not None:
        # Module 5's tables are system-read (policy ``using (true)``); without the
        # system role the screen says headlines are not available.
        ctx.news = build_pg_news(system_engine, utc_now)
    wire_model(ctx)
    return ctx


def _trading_port(local: Any, fortitude_env: str, env: Mapping[str, str] | None = None) -> Any:
    """The engine owns the paper venue; the api reaches it through the trade bridge.

    With ``ENGINE_BRIDGE_TOKEN`` set the api holds an :class:`EngineTrading`:
    session calls go to the engine and plain reads stay here. Without it (local
    development, the browser suite, where no engine process runs) the api runs
    the trade service in-process as before, and its own loop advances stops.
    Production refuses to start without the bridge, so the venue can never again
    quietly have two owners.
    """
    import structlog

    from fortitude_api.engine_trading import EngineTrading
    from fortitude_core.config import ConfigError
    from fortitude_core.net.engine_bridge import engine_bridge_from_env

    client = engine_bridge_from_env(env)
    if client is None:
        if fortitude_env.strip() == "prod":
            raise ConfigError(
                "ENGINE_BRIDGE_TOKEN is not set; in production the engine owns the "
                "paper venue and the api must reach it through the trade bridge"
            )
        structlog.get_logger().info("api.trading", owner="api")
        return local
    structlog.get_logger().info("api.trading", owner="engine")
    return EngineTrading(local, client)


def wire_model(ctx: Ctx, env: Mapping[str, str] | None = None) -> None:
    """Give the api its model, through the agent's loopback bridge, or leave it off.

    The api holds no model key. With ``MODEL_BRIDGE_TOKEN`` set, the plain-words
    rule read-back, Ask Kisa and the research answer all reach the model through
    ``fortitude_core.net.model_bridge``; without it they answer 503 with a plain
    sentence, as before.
    """
    import structlog

    from fortitude_api.model_port import ApiModel, BridgeRules
    from fortitude_core.net.model_bridge import bridge_from_env

    client = bridge_from_env(env)
    ctx.model = ApiModel(client)
    if client is not None:
        ctx.rules = BridgeRules(ctx.store, ctx.model, ctx.clock)
    structlog.get_logger().info("api.model", bridge="on" if client is not None else "off")


POLL_SECONDS = 5


async def _poll_trading(app: FastAPI) -> None:
    """Make sure someone is advancing the paper venue, so a stop fires on the price.

    In production the engine owns the venue and its stop watcher does this every
    2 s; here the api only checks the engine is there and covers for it if it
    stays unreachable (``EngineTrading.standby_pass``). With no engine (local
    development, the browser suite) the api's in-process service is the venue,
    and this advances it as before. A failed pass is logged and the loop carries
    on: it must never take the api down, and an exit is never gated on it.
    """
    import structlog

    log = structlog.get_logger()
    while True:
        await asyncio.sleep(POLL_SECONDS)
        try:
            trading = app.state.ctx.trading
            standby = getattr(trading, "standby_pass", None)
            if standby is not None:
                await standby()
                continue
            poll = getattr(trading, "poll_sessions", None)
            if poll is not None:
                await poll()
        except Exception as error:
            log.warning("trading_poll_failed", error_type=type(error).__name__)


def create_app(ctx: Ctx | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if getattr(app.state, "ctx", None) is None:
            app.state.ctx = build_real_ctx()
        poller = asyncio.create_task(_poll_trading(app)) if ctx is None else None
        yield
        if poller is not None:
            poller.cancel()
        if ctx is None:
            from fortitude_core.db import dispose_engines

            await app.state.ctx.trading.aclose()
            await dispose_engines()

    # No /docs, /redoc or /openapi.json in production: they mapped every admin
    # route for anyone (security review 26 Nov, R7). ``app.openapi()`` still
    # builds the document, which is all ``make gen-api`` needs.
    env = ctx.config.settings.fortitude_env if ctx else os.environ.get("FORTITUDE_ENV", "local")
    public_docs = env.strip() != "prod"
    app = FastAPI(
        title="Fortitude api",
        version=__version__,
        summary="Auth, onboarding, admin and settings for Fortitude.",
        openapi_url="/openapi.json" if public_docs else None,
        docs_url="/docs" if public_docs else None,
        redoc_url="/redoc" if public_docs else None,
        lifespan=lifespan,
    )
    app.state.ctx = ctx
    app.add_exception_handler(ServiceError, service_error_handler)
    app.include_router(router)
    app.include_router(reporting_router)
    app.include_router(trader_router)
    app.include_router(trade_router)
    app.include_router(nudge_router)
    app.include_router(calendar_router)
    app.include_router(feedback_router)
    app.add_middleware(PushOriginGuard)
    app.add_middleware(RequestTiming)

    origin = (ctx.config.settings.app_origin if ctx else "http://localhost:3000").rstrip("/")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-Fortitude-CSRF"],
    )

    @app.get("/healthz", response_model=Healthz)
    def healthz() -> Healthz:
        """Is the process alive? Nothing else is checked here on purpose."""
        return Healthz(ok=True)

    @app.get(
        "/readyz",
        response_model=Readyz,
        responses={503: {"model": Readyz, "description": "Not ready"}},
    )
    async def readyz(request: Request) -> JSONResponse:
        """Can the process serve traffic? The database answers and prices are fresh.

        503 when any check fails, so the deploy gate and the uptime monitor see
        a broken database or stalled ingest that ``/healthz`` cannot.
        """
        current: Ctx | None = getattr(request.app.state, "ctx", None)
        checks = await current.readiness.checks() if current is not None else {}
        body = Readyz(ok=all(checks.values()), checks=checks)
        return JSONResponse(body.model_dump(), status_code=200 if body.ok else 503)

    return app


app = create_app()
