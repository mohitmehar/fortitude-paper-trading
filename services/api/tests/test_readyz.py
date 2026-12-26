"""``GET /readyz`` (R4): 200 only when the database answers and prices are fresh."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from api_helpers import build_world

from fortitude_api.main import create_app
from fortitude_api.readiness import fresh

NOW = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)


@dataclass
class _Probe:
    result: dict[str, bool]

    async def checks(self) -> dict[str, bool]:
        return dict(self.result)


async def _get(probe: _Probe | None) -> httpx.Response:
    ctx = build_world()[0]
    if probe is not None:
        ctx.readiness = probe
    app = create_app(ctx)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get("/readyz")


@pytest.mark.asyncio
async def test_ready_when_every_check_passes() -> None:
    r = await _get(_Probe({"database": True, "prices": True}))
    assert r.status_code == 200
    assert r.json() == {"ok": True, "checks": {"database": True, "prices": True}}


@pytest.mark.asyncio
async def test_stale_prices_are_not_ready() -> None:
    r = await _get(_Probe({"database": True, "prices": False}))
    assert r.status_code == 503
    assert r.json()["ok"] is False


@pytest.mark.asyncio
async def test_database_down_is_not_ready() -> None:
    r = await _get(_Probe({"database": False, "prices": False}))
    assert r.status_code == 503


@pytest.mark.asyncio
async def test_a_silent_stop_watcher_is_not_ready() -> None:
    r = await _get(_Probe({"database": True, "prices": True, "stops": False}))
    assert r.status_code == 503


@pytest.mark.asyncio
async def test_nothing_wired_is_ready_and_says_nothing() -> None:
    r = await _get(None)
    assert r.status_code == 200
    assert r.json() == {"ok": True, "checks": {}}


@pytest.mark.asyncio
async def test_healthz_is_unchanged() -> None:
    ctx = build_world()[0]
    ctx.readiness = _Probe({"database": False, "prices": False})
    transport = httpx.ASGITransport(app=create_app(ctx))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/healthz")
    assert r.status_code == 200


def test_fresh_boundaries() -> None:
    limit = timedelta(seconds=120)
    assert fresh(NOW - timedelta(seconds=120), NOW, limit)
    assert not fresh(NOW - timedelta(seconds=121), NOW, limit)
    assert not fresh(None, NOW, limit)
