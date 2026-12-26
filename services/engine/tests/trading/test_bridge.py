"""The engine's trade bridge: who may ask, what may be asked, and how a no comes back."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from fortitude_engine import main
from fortitude_engine.trading import bridge
from fortitude_engine.trading.models import ResetBlocked, StopMoved, TradeRefusal

TOKEN = "t" * 40
USER = uuid4()


class FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, UUID, dict[str, Any]]] = []

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        self.calls.append(("move_stop", user_id, {"symbol": symbol, "stop": stop}))
        if symbol == "nope":
            raise TradeRefusal(409, "NO_POSITION", "You have no open trade in that.")
        if symbol == "boom":
            raise RuntimeError("a bug")
        return StopMoved(
            symbol=symbol,
            display_name="Gold",
            stop_client_order_id="FT-1127-0001-a",
            stop_price=stop,
            previous_stop_price=Decimal("2000.5"),
            direction="tightened",
            loss_at_stop_paise=1200,
            previous_loss_at_stop_paise=1500,
        )

    async def reset_account(self, user_id: UUID, starting_paise: int) -> Any:
        raise ResetBlocked("stale_price", 42)

    async def poll_sessions(self) -> int:  # pragma: no cover - must never be reached
        raise AssertionError("not bridged")


@pytest.fixture
def svc() -> Iterator[FakeService]:
    fake = FakeService()
    bridge.configure(fake, TOKEN)
    yield fake
    bridge.configure(None, None)


def _post(method: str, body: Any, token: str | None = TOKEN) -> Any:
    headers = {"authorization": f"Bearer {token}"} if token else {}
    return TestClient(main.app).post(f"/internal/trade/{method}", json=body, headers=headers)


def _move(symbol: str = "GOLDUSD") -> dict[str, Any]:
    return {"user_id": str(USER), "args": {"symbol": symbol, "stop": "2010.25"}}


def test_a_call_runs_on_the_engines_service_and_comes_back_as_json(svc: FakeService) -> None:
    reply = _post("move_stop", _move())
    assert reply.status_code == 200
    assert reply.json()["value"]["stop_price"] == "2010.25"
    assert svc.calls == [("move_stop", USER, {"symbol": "GOLDUSD", "stop": Decimal("2010.25")})]


def test_without_the_token_nothing_runs(svc: FakeService) -> None:
    assert _post("move_stop", _move(), token=None).status_code == 401
    assert _post("move_stop", _move(), token="x" * 40).status_code == 401
    assert svc.calls == []


def test_with_no_token_configured_the_bridge_is_off() -> None:
    bridge.configure(FakeService(), None)
    try:
        assert _post("move_stop", _move()).status_code == 503
    finally:
        bridge.configure(None, None)


def test_only_bridged_methods_and_only_their_own_arguments(svc: FakeService) -> None:
    assert _post("poll_sessions", {"user_id": str(USER)}).status_code == 404
    assert _post("_session", {"user_id": str(USER)}).status_code == 404
    extra = _move()
    extra["args"]["user_id"] = str(uuid4())  # never a second trader by the back door
    assert _post("move_stop", extra).status_code == 422
    assert _post("move_stop", {"user_id": "not-a-uuid", "args": {}}).status_code == 422
    assert svc.calls == []


def test_a_refusal_is_an_answer_with_its_sentence(svc: FakeService) -> None:
    reply = _post("move_stop", _move("nope"))
    assert reply.status_code == 200
    assert reply.json() == {
        "refusal": {
            "status": 409,
            "code": "NO_POSITION",
            "message": "You have no open trade in that.",
        }
    }
    blocked = _post("reset_account", {"user_id": str(USER), "args": {"starting_paise": 1}})
    assert blocked.json() == {"reset_blocked": {"reason": "stale_price", "price_age_seconds": 42}}


def test_a_bug_is_a_500_without_its_message(svc: FakeService) -> None:
    reply = _post("move_stop", _move("boom"))
    assert reply.status_code == 500
    assert "a bug" not in reply.text


def test_the_token_has_a_floor() -> None:
    assert bridge.bridge_token_from_env({"ENGINE_BRIDGE_TOKEN": "short"}) is None
    assert bridge.bridge_token_from_env({}) is None
    assert bridge.bridge_token_from_env({"ENGINE_BRIDGE_TOKEN": TOKEN}) == TOKEN
