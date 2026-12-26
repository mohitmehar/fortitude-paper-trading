"""Public, unauthenticated, rate-limited reads. Nothing else.

``fortitude_core.net.safe_fetch`` does not exist yet (it lands in F10, and the
module docstring there says so). Until it does, this module is the only way the
scanner touches the network, and it is deliberately narrower than ``safe_fetch``:
it fetches **only** from a fixed allow-list of public market-data hosts that are
written in code, never from a URL that came from data.

What it refuses, each with a test:

- any host not on the allow-list, and any scheme but https;
- any query parameter that smells of a credential (``signature``, ``apiKey``,
  ``token`` ...), because an endpoint that needs one is an authenticated endpoint;
- redirects (a redirect could leave the allow-list);
- responses over 8 MB or slower than 10 s;
- sending any header but ``User-Agent`` and ``Accept``: no ``Authorization``, no
  API-key header, no cookies.

CI never calls the network: the job's tests use ``FixtureFetcher``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

import httpx
from aiolimiter import AsyncLimiter

#: Public market-data hosts only. Adding one is a code change and a review.
#:
#: One host, on the owner's decision of 12 Nov 2026: the scanner reads Binance
#: and nothing else. That settles OPEN-QUESTIONS Q22 by removing the problem
#: rather than excusing it - our own price venue was on this list, which gave
#: the repo a second route to it and put a named exemption inside a rule
#: CLAUDE.md calls non-negotiable. With the host gone there is no second route,
#: and the rule needs no exemption.
#:
#: The bybit, okx and delta collectors in ``venues.py`` are kept and still
#: tested, because they are correct code and this is a decision that could
#: reverse. They are unreachable while their hosts are off this list, which is
#: the point: the allow-list is the enforcement, not the wiring.
ALLOWED_HOSTS: Final = frozenset({"fapi.binance.com"})
_CREDENTIAL_PARAMS: Final = frozenset(
    {"signature", "sign", "apikey", "key", "secret", "token", "auth"}
)
MAX_BYTES: Final = 8 * 1024 * 1024
TIMEOUT_SECONDS: Final = 10.0
USER_AGENT: Final = "fortitude-desk-scanner/1 (public market data; contact: ops)"


class FetchError(RuntimeError):
    """The read was refused or failed. The job records it and carries on."""


class Fetcher(Protocol):
    async def get_json(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, Any]:
        """Returns ``(the exact URL read, parsed JSON)``."""
        ...


def check_public_url(
    url: str,
    params: Mapping[str, str] | None,
    allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise FetchError("only https is allowed")
    if parts.hostname not in allowed_hosts:
        raise FetchError(f"{parts.hostname!r} is not on the public-data allow-list")
    if parts.username or parts.password:
        raise FetchError("credentials in a URL are refused")
    raw = list(params or {}) + [pair.split("=", 1)[0] for pair in parts.query.split("&") if pair]
    # Spelling variants of one name (snake, kebab, camel) are the same parameter.
    names = {name.lower().replace("_", "").replace("-", "") for name in raw}
    bad = names & _CREDENTIAL_PARAMS
    if bad:
        raise FetchError(f"a request that needs {sorted(bad)} is an authenticated one; refused")


class HttpPublicFetcher:
    """Allow-listed, rate-limited GETs. ``transport`` is for tests (``MockTransport``)."""

    def __init__(
        self,
        *,
        requests_per_second: float = 2.0,
        transport: httpx.AsyncBaseTransport | None = None,
        allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
    ) -> None:
        self._allowed = allowed_hosts
        self._limiters: dict[str, AsyncLimiter] = {}
        self._rate = requests_per_second
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            cookies=None,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_json(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, Any]:
        check_public_url(url, params, self._allowed)
        host = urlsplit(url).hostname or ""
        limiter = self._limiters.setdefault(host, AsyncLimiter(self._rate, 1))
        async with limiter:
            try:
                response = await self._client.get(url, params=dict(params or {}))
            except httpx.HTTPError as error:
                raise FetchError(f"{host}: {type(error).__name__}") from error
        if response.status_code != 200:
            raise FetchError(f"{host}: HTTP {response.status_code}")
        if len(response.content) > MAX_BYTES:
            raise FetchError(f"{host}: response too large")
        try:
            return str(response.url), response.json()
        except ValueError as error:
            raise FetchError(f"{host}: not JSON") from error


class FixtureFetcher:
    """Serves recorded responses by URL path. Used by every test; never opens a socket.

    ``routes`` maps ``"host/path"`` (no scheme, no query) to a fixture file name.
    A route that is not listed raises, so a test cannot quietly reach for a URL
    it did not declare.
    """

    def __init__(
        self,
        directory: Path,
        routes: Mapping[str, str],
        allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
    ) -> None:
        self._allowed = allowed_hosts
        self._directory = directory
        self._routes = dict(routes)
        self.requested: list[str] = []

    async def get_json(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, Any]:
        check_public_url(
            url, params, self._allowed
        )  # fixtures obey the same rules as the real thing
        parts = urlsplit(url)
        key = f"{parts.hostname}{parts.path}"
        selector = (params or {}).get("symbol") or (params or {}).get("instId")
        route = self._routes.get(f"{key}?{selector}") if selector else None
        route = route or self._routes.get(key)
        if route is None:
            raise FetchError(f"no fixture for {key}")
        full = url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")
        self.requested.append(full)
        return full, json.loads((self._directory / route).read_text(encoding="utf-8"))
