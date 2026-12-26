"""Start the agent runner.

    python -m fortitude_agent

Drives the thesis agent (driver.py). Without a risk gate and a model key it only
reports what it is waiting for. With ``MODEL_BRIDGE_TOKEN`` set it also serves the
loopback model bridge (bridge.py) the api and the worker reach the model through.
"""

from __future__ import annotations

import asyncio
import sys

import structlog

from fortitude_agent.config import AgentConfig
from fortitude_agent.ports import RiskGate
from fortitude_core.config import ConfigError, dotenv_into_environ, load_settings
from fortitude_core.db import use_selector_event_loop
from fortitude_core.logging import configure_logging

log = structlog.get_logger()


def _env() -> None:
    """Fold `.env` into the environment, as every other service does.

    docs/OWNER-SETUP.md tells the owner to put ANTHROPIC_API_KEY and the
    database URLs in `.env`. This service used to read os.environ alone, so a
    key placed exactly where the documentation says would report
    "ANTHROPIC_API_KEY is not set" and the service would idle, correctly and
    unhelpfully. The real environment still wins; `.env` only fills gaps.
    """
    from pathlib import Path

    dotenv_into_environ(Path(__file__).resolve().parents[3] / ".env")


def _database_state() -> str:
    """What the adapters would find, without starting anything."""
    import os

    _env()

    agent_url, system_url = (
        os.environ.get("DATABASE_URL_AGENT"),
        os.environ.get("DATABASE_URL_SYSTEM"),
    )
    if not agent_url or not system_url:
        return "off: DATABASE_URL_AGENT and DATABASE_URL_SYSTEM are both needed"
    from fortitude_agent.store.capabilities import missing
    from fortitude_agent.store.db import AgentDb

    try:
        absent = missing(AgentDb(agent_url))
    except Exception as error:
        return f"unreachable: {type(error).__name__}"
    return "ready" if not absent else f"schema incomplete, missing: {', '.join(absent)}"


async def run(gate: RiskGate | None = None) -> None:
    """Drive the loop until stopped.

    ``gate`` is the engine's risk check, supplied by whatever composes the process
    (this service may not import the engine). ``python -m fortitude_agent`` supplies
    none, so it enumerates, reports and proposes nothing: see ``driver``.
    """
    import os

    from fortitude_agent.config import AgentConfig
    from fortitude_agent.wiring import PgConnections, build_driver

    _env()
    cfg = AgentConfig.from_env()
    log.info(
        "agent.starting",
        model_calls="enabled" if cfg.gateway_ready else "off: ANTHROPIC_API_KEY is not set",
        risk_gate="supplied" if gate is not None else "absent: nothing will be proposed",
        model_large=cfg.model_large,
        model_small=cfg.model_small,
        database=_database_state(),
        tick_seconds=cfg.tick_seconds,
    )
    agent_url = os.environ.get("DATABASE_URL_AGENT", "")
    system_url = os.environ.get("DATABASE_URL_SYSTEM", "")
    stop = asyncio.Event()
    bridge_task = _start_bridge(cfg)
    try:
        if not agent_url or not system_url:
            # Stay up so systemd does not read a clean exit as a crash loop, and keep saying why.
            while True:
                log.error("agent.heartbeat", state="stuck", detail=_database_state())
                await asyncio.sleep(cfg.recheck_minutes * 60)
        driver = build_driver(cfg, PgConnections(agent_url, system_url), gate=gate)
        await driver.serve(stop)
    finally:
        if bridge_task is not None:
            bridge_task.cancel()


def _start_bridge(cfg: AgentConfig) -> asyncio.Task[None] | None:
    """The loopback model bridge (``bridge.py``), when ``MODEL_BRIDGE_TOKEN`` is set.

    It runs beside the driver in this process because this is the process that
    holds the key. Without a token, or without a key, it is off and says so once.
    """
    import os

    from fortitude_agent.bridge import BridgeConfig, ModelBridge, serve_bridge
    from fortitude_agent.transport import AnthropicTransport

    bcfg = BridgeConfig.from_env(os.environ)
    if not bcfg.enabled or not cfg.gateway_ready:
        reason = "MODEL_BRIDGE_TOKEN is not set" if not bcfg.enabled else "no model key"
        log.info("bridge.off", reason=reason)
        return None
    bridge = ModelBridge(cfg, bcfg, AnthropicTransport(cfg))

    async def run_bridge() -> None:
        try:
            await serve_bridge(bridge, bcfg)
        except Exception as error:  # never take the agent loop down with it
            log.error("bridge.stopped", error_type=type(error).__name__)

    return asyncio.create_task(run_bridge())


def main() -> None:
    # Before anything opens a connection (see fortitude_core.db).
    use_selector_event_loop()

    try:
        settings = load_settings()
    except ConfigError as error:
        print(f"fortitude-agent: refusing to start: {error}", file=sys.stderr)  # noqa: T201
        raise SystemExit(78) from error  # EX_CONFIG

    configure_logging(
        service=settings.service_name,
        env=settings.fortitude_env,
        git_sha=settings.git_sha,
        level=settings.log_level,
        fmt="console" if settings.log_format == "console" else "json",
    )
    asyncio.run(run())


if __name__ == "__main__":
    main()
