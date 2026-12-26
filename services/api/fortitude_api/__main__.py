"""Start the api.

    python -m fortitude_api

Config is validated and logging configured **before** uvicorn binds a port, so
a misconfigured service never reaches the point of answering a health check.
In production systemd runs this behind Caddy on 127.0.0.1:8000.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

from fortitude_core.config import ConfigError, load_settings
from fortitude_core.db import use_selector_event_loop
from fortitude_core.logging import configure_logging


def main() -> None:
    # Before anything opens a connection (see fortitude_core.db).
    use_selector_event_loop()

    try:
        settings = load_settings()
    except ConfigError as error:
        # Before logging is configured, so this goes to stderr plainly. A
        # config failure has to be readable in `journalctl` without a JSON
        # parser.
        print(f"fortitude-api: refusing to start: {error}", file=sys.stderr)  # noqa: T201
        raise SystemExit(78) from error  # EX_CONFIG

    configure_logging(
        service=settings.service_name,
        env=settings.fortitude_env,
        git_sha=settings.git_sha,
        level=settings.log_level,
        fmt="console" if settings.log_format == "console" else "json",
    )

    local = settings.fortitude_env == "local"
    here = Path(__file__).resolve().parent

    uvicorn.run(
        "fortitude_api.main:app",
        host=os.environ.get("API_BIND", "127.0.0.1"),
        port=int(os.environ.get("API_PORT", "8000")),
        reload=local,
        # Watch this service and the shared package, not the whole repo:
        # otherwise editing the engine restarts the api, and the log fills with
        # reloads nobody asked for.
        reload_dirs=[str(here), str(here.parents[2] / "packages" / "core-py")] if local else None,
        # Our chain owns formatting; uvicorn's own config would print beside it.
        log_config=None,
    )


if __name__ == "__main__":
    main()
