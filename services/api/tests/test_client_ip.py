"""The caller's address behind the web proxy: when the api believes a forwarded one.

The api host is public, so an unauthenticated ``x-fortitude-client-ip`` would let
anyone pick their own limiter bucket. The header counts only beside the shared
secret. The token is generated per run; no value is committed (rule 12).
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator

import httpx
import pytest
from api_helpers import World, build_world

from fortitude_api.config import load_api_config
from fortitude_api.main import create_app
from fortitude_core.config import ConfigError

TOKEN = secrets.token_urlsafe(32)
PROXY_IP = "203.0.113.7"

ENV_BASE = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "api",
    "DATABASE_URL_APP": "postgresql+psycopg://fortitude_app@localhost/test",
    "OTP_PEPPER": "unit-test-pepper",
}


async def _world(extra: dict[str, str]) -> AsyncIterator[World]:
    ctx, store, clock, mailer, sms, push, wallet = build_world(extra)
    app = create_app(ctx)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(PROXY_IP, 1234)),
        base_url="http://test",
    ) as client:
        yield World(ctx, store, clock, mailer, sms, push, client, wallet)


@pytest.fixture
async def tw() -> AsyncIterator[World]:
    async for w in _world({"FORTITUDE_PROXY_TOKEN": TOKEN}):
        yield w


@pytest.fixture
async def nw() -> AsyncIterator[World]:
    async for w in _world({}):
        yield w


_n = 0


async def _ask(w: World, headers: dict[str, str]) -> int:
    global _n
    _n += 1
    r = await w.client.post(
        "/v1/access-requests",
        json={"email": f"t{_n}@example.com", "mobile": f"98123{_n:05d}", "name": "T"},
        headers=headers,
    )
    return r.status_code


def _fwd(ip: str, token: str | None = TOKEN) -> dict[str, str]:
    h = {"x-fortitude-client-ip": ip}
    if token is not None:
        h["x-fortitude-proxy-token"] = token
    return h


async def _burn(w: World, headers: dict[str, str], n: int = 3) -> None:
    for _ in range(n):
        assert await _ask(w, headers) == 202


async def test_header_is_ignored_when_no_token_is_configured(nw: World) -> None:
    # Three requests each claiming a different address still share one bucket.
    for ip in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):
        assert await _ask(nw, _fwd(ip)) == 202
    assert await _ask(nw, _fwd("198.51.100.4")) == 429


async def test_header_is_ignored_without_the_token(tw: World) -> None:
    await _burn(tw, _fwd("198.51.100.1", None))
    assert await _ask(tw, _fwd("198.51.100.2", None)) == 429


async def test_header_is_ignored_with_the_wrong_token(tw: World) -> None:
    wrong = secrets.token_urlsafe(32)
    await _burn(tw, _fwd("198.51.100.1", wrong))
    assert await _ask(tw, _fwd("198.51.100.2", wrong)) == 429


async def test_right_token_gives_each_forwarded_address_its_own_bucket(tw: World) -> None:
    await _burn(tw, _fwd("198.51.100.1"))
    assert await _ask(tw, _fwd("198.51.100.1")) == 429  # same address shares one
    assert await _ask(tw, _fwd("198.51.100.2")) == 202  # another has its own
    assert await _ask(tw, {}) == 202  # no header: the socket address, untouched


async def test_ipv6_is_accepted(tw: World) -> None:
    await _burn(tw, _fwd("2001:db8::1"))
    assert await _ask(tw, _fwd("2001:db8::1")) == 429
    assert await _ask(tw, _fwd("2001:db8::2")) == 202


async def test_malformed_address_falls_back_to_the_socket(tw: World) -> None:
    await _burn(tw, _fwd("not-an-ip"))
    assert await _ask(tw, _fwd("also bad")) == 429
    assert await _ask(tw, {}) == 429  # both landed on the socket's bucket


def test_token_must_be_long_enough() -> None:
    with pytest.raises(ConfigError) as err:
        load_api_config({**ENV_BASE, "FORTITUDE_PROXY_TOKEN": "short"})
    assert "FORTITUDE_PROXY_TOKEN" in str(err.value) and "short" not in str(err.value)


def test_unset_token_means_off() -> None:
    assert load_api_config(ENV_BASE).proxy_token == b""


def test_per_ip_limits_are_configurable_with_the_same_defaults() -> None:
    d = load_api_config(ENV_BASE)
    assert (d.access_requests_per_ip_hour, d.otp_max_sends_per_ip_hour) == (3, 20)
    assert d.otp_max_verifies_per_ip_hour == 60
    c = load_api_config(
        {
            **ENV_BASE,
            "ACCESS_REQUESTS_PER_IP_HOUR": "7",
            "OTP_MAX_SENDS_PER_IP_HOUR": "9",
            "OTP_MAX_VERIFIES_PER_IP_HOUR": "11",
        }
    )
    assert (c.access_requests_per_ip_hour, c.otp_max_sends_per_ip_hour) == (7, 9)
    assert c.otp_max_verifies_per_ip_hour == 11


async def _signed_in(w: World) -> None:
    from api_helpers import sign_in

    w.store.add_user(email="founder@example.com", role="admin")
    await sign_in(w, w.client, "founder@example.com")


async def test_a_write_from_the_web_server_needs_no_csrf_value(tw: World) -> None:
    """Finding 2: the web server's same-origin check, vouched for by the secret, is the guard."""
    await _signed_in(tw)
    proxied = {"x-fortitude-proxy-token": TOKEN}
    assert (await tw.client.post("/v1/me/notice-viewed", headers=proxied)).status_code == 204
    wrong = {"x-fortitude-proxy-token": "x" * 40}
    assert (await tw.client.post("/v1/me/notice-viewed", headers=wrong)).status_code == 403
    assert (await tw.client.post("/v1/me/notice-viewed")).status_code == 403
    # The api's own Origin check still applies on top.
    evil = {**proxied, "Origin": "https://evil.example"}
    assert (await tw.client.post("/v1/me/notice-viewed", headers=evil)).status_code == 403


async def test_without_the_secret_a_write_still_needs_its_csrf_value(nw: World) -> None:
    await _signed_in(nw)
    proxied = {"x-fortitude-proxy-token": TOKEN}
    assert (await nw.client.post("/v1/me/notice-viewed", headers=proxied)).status_code == 403
