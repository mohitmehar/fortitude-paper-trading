"""Start the engine.

    python -m fortitude_engine

Config is validated and logging configured before anything binds. Then two
things run in one event loop: the HTTP surface in ``main.py`` (health, readiness,
spec validation and the api's trade bridge) and the supervisor in ``runtime.py``
- market-data ingest, the stop watcher, the reconciler and a heartbeat, each
failing independently. Restart recovery of open positions and their stops happens on the stop
watcher's first pass (``trading/recovery.py``).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys

import uvicorn

from fortitude_core.config import ConfigError, load_settings
from fortitude_core.db import use_selector_event_loop
from fortitude_core.logging import configure_logging


async def serve(settings: object) -> None:
    from fortitude_core.config import Settings
    from fortitude_core.db import dispose_engines, get_engine
    from fortitude_engine import supervisor as supervision
    from fortitude_engine.runtime import build_supervisor
    from fortitude_engine.trading import bridge

    assert isinstance(settings, Settings)
    engine = get_engine(settings.database_url())
    supervisor, trading = build_supervisor(settings, engine)
    supervision.set_current(supervisor)
    # The api reaches this process's one paper venue through the bridge.
    bridge.configure(trading, bridge.bridge_token_from_env(os.environ))

    server = uvicorn.Server(
        uvicorn.Config(
            "fortitude_engine.main:app",
            host=os.environ.get("METRICS_BIND", "127.0.0.1"),
            port=int(os.environ.get("METRICS_PORT_ENGINE", "9101")),
            log_config=None,
        )
    )
    stop = asyncio.Event()
    running = asyncio.create_task(supervisor.run(stop), name="supervisor")
    try:
        # uvicorn installs its own SIGINT/SIGTERM handling and returns when asked
        # to exit; the supervisor is stopped right after it, never before.
        await server.serve()
    finally:
        stop.set()
        await running
        supervision.set_current(None)
        bridge.configure(None, None)
        await trading.aclose()
        await dispose_engines()


def main() -> None:
    # Before anything opens a connection (see fortitude_core.db).
    use_selector_event_loop()

    try:
        settings = load_settings()
    except ConfigError as error:
        print(f"fortitude-engine: refusing to start: {error}", file=sys.stderr)  # noqa: T201
        raise SystemExit(78) from error  # EX_CONFIG

    configure_logging(
        service=settings.service_name,
        env=settings.fortitude_env,
        git_sha=settings.git_sha,
        level=settings.log_level,
        fmt="console" if settings.log_format == "console" else "json",
    )

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve(settings))


if __name__ == "__main__":
    main()
