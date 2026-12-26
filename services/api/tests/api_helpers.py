"""Fixtures: the real app over the in-memory store and fake transports."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

import httpx
import pytest
from api_fakes import Clock, FakeMailer, FakePush, FakeSms, MemStore

from fortitude_api.config import load_api_config
from fortitude_api.context import Ctx
from fortitude_api.main import create_app
from fortitude_api.wallet import NullWallet

ENV = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "api",
    "DATABASE_URL_APP": "postgresql+psycopg://fortitude_app@localhost/test",
    "OTP_PEPPER": "unit-test-pepper",
    "STRATEGY_RUNS_ENABLED": "true",
}


@dataclass
class World:
    ctx: Ctx
    store: MemStore
    clock: Clock
    mailer: FakeMailer
    sms: FakeSms
    push: FakePush
    client: httpx.AsyncClient
    wallet: NullWallet

    def client_for(self, *, ip: str = "203.0.113.7") -> httpx.AsyncClient:
        app = self.client._transport.app  # type: ignore[attr-defined]
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(ip, 1234)), base_url="http://test"
        )


def build_world(
    extra_env: dict[str, str] | None = None,
) -> tuple[Ctx, MemStore, Clock, FakeMailer, FakeSms, FakePush, NullWallet]:
    clock = Clock()
    store = MemStore(clock)
    mailer, sms, push, wallet = FakeMailer(), FakeSms(), FakePush(), NullWallet()
    config = load_api_config({**ENV, **(extra_env or {})})
    ctx = Ctx(
        config=config, store=store, mailer=mailer, sms=sms, push=push, wallet=wallet, clock=clock
    )
    return ctx, store, clock, mailer, sms, push, wallet


@pytest.fixture
async def world() -> AsyncIterator[World]:
    ctx, store, clock, mailer, sms, push, wallet = build_world()
    app = create_app(ctx)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.7", 1234)),
        base_url="http://test",
    ) as client:
        yield World(ctx, store, clock, mailer, sms, push, client, wallet)


async def sign_in(w: World, client: httpx.AsyncClient, email: str) -> dict[str, str]:
    """Sign an existing user in through the real endpoints; returns the CSRF header."""
    sent = await client.post("/v1/auth/otp/send", json={"identifier": email, "channel": "email"})
    assert sent.status_code == 200, sent.text
    verified = await client.post(
        "/v1/auth/otp/verify", json={"identifier": email, "code": w.mailer.last_code()}
    )
    assert verified.status_code == 200, verified.text
    return {"X-Fortitude-CSRF": verified.json()["csrf"]}


@pytest.fixture
def admin_id(world: World) -> UUID:
    return world.store.add_user(email="founder@example.com", role="admin")


async def invite_and_sign_in(
    w: World,
    admin_headers: dict[str, str],
    admin_client: httpx.AsyncClient,
    email: str = "ravi@example.com",
) -> tuple[httpx.AsyncClient, dict[str, str]]:
    """Request, approve, redeem and verify. Returns a signed-in client and its CSRF header."""
    req = await w.client.post(
        "/v1/access-requests", json={"email": email, "mobile": "9812345678", "name": "Ravi"}
    )
    assert req.status_code == 202
    pending = (await admin_client.get("/v1/admin/access-requests")).json()["requests"]
    rid = next(r["id"] for r in pending if r["email"] == email)
    approved = await admin_client.post(
        f"/v1/admin/access-requests/{rid}/approve", headers=admin_headers
    )
    assert approved.status_code == 200, approved.text
    invite = w.mailer.last_invite()
    trader = w.client_for(ip="198.51.100.9")
    opened = await trader.post("/v1/auth/invite/open", json={"invite": invite})
    assert opened.status_code == 200, opened.text
    redeemed = await trader.post(
        "/v1/auth/invite/redeem", json={"invite": invite, "channel": "email"}
    )
    assert redeemed.status_code == 200, redeemed.text
    verified = await trader.post(
        "/v1/auth/otp/verify", json={"identifier": email, "code": w.mailer.last_code()}
    )
    assert verified.status_code == 200, verified.text
    return trader, {"X-Fortitude-CSRF": verified.json()["csrf"]}


async def finish_onboarding(
    trader: httpx.AsyncClient, headers: dict[str, str], answer: str = "charts"
) -> None:
    from fortitude_api.config import load_api_config as _  # noqa: F401

    me = (await trader.get("/v1/me")).json()
    version = (await trader.get("/v1/terms")).json()["version"]
    assert (await trader.post("/v1/me/notice-viewed", headers=headers)).status_code == 204
    assert me["next_step"] == "notice"
    consent = await trader.post(
        "/v1/consents",
        json={"kind": "terms", "version": version, "accepted": True},
        headers=headers,
    )
    assert consent.status_code == 200, consent.text
    decided = await trader.put("/v1/me/preferences", json={"decide": answer}, headers=headers)
    assert decided.status_code == 200, decided.text
