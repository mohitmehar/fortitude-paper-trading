"""The interactive docs and the OpenAPI map are for development, not production.

In production they listed every admin route to anyone (security review 26 Nov,
R7). The schema itself is still built from code, so ``make gen-api`` works.
"""

from __future__ import annotations

import httpx
import pytest

from fortitude_api.main import create_app

PATHS = ("/docs", "/redoc", "/openapi.json")


async def _status(app_env: str, path: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("FORTITUDE_ENV", app_env)
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return (await client.get(path)).status_code


@pytest.mark.parametrize("path", PATHS)
async def test_production_serves_no_docs(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert await _status("prod", path, monkeypatch) == 404


@pytest.mark.parametrize("path", PATHS)
async def test_local_still_serves_them(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert await _status("local", path, monkeypatch) == 200


def test_the_schema_is_still_built_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORTITUDE_ENV", "prod")
    assert "/v1/auth/otp/verify" in create_app().openapi()["paths"]
