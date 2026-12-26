"""How long each request took, on the response and in the log (system review, finding 9).

Nothing on the server recorded request timings, so every latency above the box
was a guess. Each response now carries ``Server-Timing: app;dur=<ms>`` (the
browser's network panel shows it) and each request writes one ``api.request``
line with the route's template - never its filled-in path, so no id or query
string reaches the log (rule 12) - the status and the milliseconds.
"""

from __future__ import annotations

import time
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

__all__ = ["RequestTiming"]

log = structlog.get_logger(__name__)


class RequestTiming:
    """Pure ASGI, so a streamed or long response is not buffered to time it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        began = time.perf_counter()
        status = 500

        async def timed_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                ms = (time.perf_counter() - began) * 1000
                headers = list(message.get("headers", []))
                headers.append((b"server-timing", f"app;dur={ms:.1f}".encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        finally:
            route: Any = scope.get("route")
            log.info(
                "api.request",
                method=scope.get("method"),
                route=getattr(route, "path", "unmatched"),
                status=status,
                ms=round((time.perf_counter() - began) * 1000, 1),
            )
