"""Narrow public fetcher for Module 5 (``safe_fetch`` does not exist yet).

Same shape as ``scanner/fetch.py`` (Module 7): a fixed https-only host
allow-list written in code, never taken from data; no redirects; no auth
headers (only User-Agent and Accept); no credential-like query parameter;
size and time caps. We only ever fetch API listings, never article or filing
bodies, so the allow-list is three hosts. One of them, Google's public file
store, holds anyone's files, so only GDELT's own folder in it is allowed.

CI uses ``FixtureFetcher`` and never opens a socket.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

import httpx

ALLOWED_HOSTS: Final = frozenset({"storage.googleapis.com", "data.sec.gov", "fred.stlouisfed.org"})
#: A shared host is allowed for this path only.
_PATH_ONLY: Final = {"storage.googleapis.com": "/data.gdeltproject.org/gdeltv2/"}
_CREDENTIAL_PARAMS: Final = frozenset(
    {"signature", "sign", "apikey", "key", "secret", "token", "auth"}
)
MAX_BYTES: Final = 4 * 1024 * 1024
TIMEOUT_SECONDS: Final = 45.0


class FetchError(RuntimeError):
    def __init__(
        self, message: str, status: int | None = None, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after  # seconds, when the source said how long to wait


class Fetcher(Protocol):
    async def get_json(
        self, url: str, params: Mapping[str, str] | None = None
    ) -> tuple[str, Any]: ...

    async def get_text(
        self, url: str, params: Mapping[str, str] | None = None
    ) -> tuple[str, str]: ...

    async def get_bytes(self, url: str, max_bytes: int) -> bytes: ...


def check_url(
    url: str, params: Mapping[str, str] | None, allowed: frozenset[str] = ALLOWED_HOSTS
) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise FetchError("only https is allowed")
    if parts.hostname not in allowed:
        raise FetchError(f"{parts.hostname!r} is not on the allow-list")
    prefix = _PATH_ONLY.get(parts.hostname or "", "/")
    if not (parts.path or "/").startswith(prefix) or ".." in parts.path or "%" in parts.path:
        raise FetchError(f"only {prefix} is allowed on {parts.hostname}")
    if parts.username or parts.password:
        raise FetchError("credentials in a URL are refused")
    raw = list(params or {}) + [p.split("=", 1)[0] for p in parts.query.split("&") if p]
    names = {n.lower().replace("_", "").replace("-", "") for n in raw}
    if bad := names & _CREDENTIAL_PARAMS:
        raise FetchError(f"a request that needs {sorted(bad)} is an authenticated one; refused")


class HttpFetcher:
    def __init__(
        self,
        *,
        user_agent: str,
        transport: httpx.AsyncBaseTransport | None = None,
        allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
    ) -> None:
        self._allowed = allowed_hosts
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={"User-Agent": user_agent, "Accept": "application/json, text/csv"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_text(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, str]:
        check_url(url, params, self._allowed)
        host = urlsplit(url).hostname or ""
        try:
            response = await self._client.get(url, params=dict(params or {}))
        except httpx.HTTPError as error:
            raise FetchError(f"{host}: {type(error).__name__}") from error
        if response.status_code != 200:
            wait = response.headers.get("retry-after", "")
            raise FetchError(
                f"{host}: HTTP {response.status_code}",
                response.status_code,
                int(wait) if wait.isascii() and wait.isdigit() else None,
            )
        if len(response.content) > MAX_BYTES:
            raise FetchError(f"{host}: response too large")
        return str(response.url), response.text

    async def get_bytes(self, url: str, max_bytes: int) -> bytes:
        """A file, given up on as soon as it passes ``max_bytes``."""
        check_url(url, None, self._allowed)
        host = urlsplit(url).hostname or ""
        body = bytearray()
        try:
            async with self._client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise FetchError(f"{host}: HTTP {response.status_code}", response.status_code)
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise FetchError(f"{host}: response too large")
        except httpx.HTTPError as error:
            raise FetchError(f"{host}: {type(error).__name__}") from error
        return bytes(body)

    async def get_json(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, Any]:
        final, text = await self.get_text(url, params)
        try:
            return final, json.loads(text)
        except ValueError as error:
            raise FetchError(f"{urlsplit(url).hostname}: not JSON") from error


class FixtureFetcher:
    """Recorded responses by ``host/path``. An undeclared route raises."""

    def __init__(
        self,
        directory: Path,
        routes: Mapping[str, str],
        allowed_hosts: frozenset[str] = ALLOWED_HOSTS,
    ) -> None:
        self._dir = directory
        self._routes = dict(routes)
        self._allowed = allowed_hosts
        self.requested: list[str] = []

    async def get_text(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, str]:
        check_url(url, params, self._allowed)
        parts = urlsplit(url)
        key = f"{parts.hostname}{parts.path}"
        selector = (params or {}).get("id") or (params or {}).get("query")
        route = (self._routes.get(f"{key}?{selector}") if selector else None) or self._routes.get(
            key
        )
        if route is None:
            raise FetchError(f"no fixture for {key}")
        self.requested.append(key + (f"?{selector}" if selector else ""))
        return url, (self._dir / route).read_text(encoding="utf-8")

    async def get_json(self, url: str, params: Mapping[str, str] | None = None) -> tuple[str, Any]:
        final, text = await self.get_text(url, params)
        return final, json.loads(text)

    async def get_bytes(self, url: str, max_bytes: int) -> bytes:
        check_url(url, None, self._allowed)
        parts = urlsplit(url)
        key = f"{parts.hostname}{parts.path}"
        if key not in self._routes:
            raise FetchError(f"no fixture for {key}")
        self.requested.append(key)
        return (self._dir / self._routes[key]).read_bytes()
