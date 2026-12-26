"""The api's side of the trade bridge: the engine owns the venue, exits never wait on it."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from fortitude_api.context import ServiceError
from fortitude_api.engine_trading import EXIT_FALLBACK, READ_FALLBACK, EngineTrading
from fortitude_api.main import _trading_port
from fortitude_core.config import ConfigError
from fortitude_core.net.engine_bridge import EngineBridgeClient, engine_bridge_from_env
from fortitude_engine import main as engine_main
from fortitude_engine.trading import bridge
from fortitude_engine.trading.bridge import BRIDGED
from fortitude_engine.trading.models import AccountView, StopMoved, TradeRefusal

TOKEN = "k" * 40
USER = uuid4()


def _moved(symbol: str, stop: Decimal) -> StopMoved:
    return StopMoved(
        symbol=symbol,
        display_name="Gold",
        stop_client_order_id="FT-1127-0001-a",
        stop_price=stop,
        previous_stop_price=None,
        direction="tightened",
        loss_at_stop_paise=900,
        previous_loss_at_stop_paise=None,
    )


class EngineSide:
    """What the engine process runs, behind the bridge."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        self.calls.append("move_stop")
        return _moved(symbol, stop)

    async def place_order(self, user_id: UUID, card_id: UUID) -> Any:
        self.calls.append("place_order")
        raise TradeRefusal(409, "CARD_EXPIRED", "This card has expired.")


class LocalSide:
    """The api's own in-process service."""

    def __init__(self) -> None:
        self.host = SimpleNamespace(sessions={})
        self.calls: list[str] = []

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        self.calls.append("move_stop")
        self.host.sessions[user_id] = object()  # as the real one would build it
        return _moved(symbol, stop)

    async def account(self, user_id: UUID) -> AccountView:
        self.calls.append("account")
        return AccountView(100, 100, 0, 100, 0, 100, 0)

    async def poll_sessions(self) -> int:
        self.calls.append("poll_sessions")
        self.host.sessions[USER] = object()
        return 1

    async def orders(self, user_id: UUID, limit: int) -> list[Any]:
        self.calls.append("orders")
        return []


def _over_asgi() -> EngineBridgeClient:
    return EngineBridgeClient(
        "http://127.0.0.1:9101", TOKEN, transport=httpx.ASGITransport(app=engine_main.app)
    )


def _refused(error: type[Exception]) -> EngineBridgeClient:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("no", request=request)

    return EngineBridgeClient(
        "http://127.0.0.1:9101", TOKEN, transport=httpx.MockTransport(handler)
    )


@pytest.fixture
def engine_side() -> Any:
    side = EngineSide()
    bridge.configure(side, TOKEN)
    yield side
    bridge.configure(None, None)


async def test_a_stop_move_runs_on_the_engine_not_here(engine_side: EngineSide) -> None:
    local = LocalSide()
    port = EngineTrading(local, _over_asgi())  # type: ignore[arg-type]
    moved = await port.move_stop(USER, "GOLDUSD", Decimal("2010.25"))
    assert moved == _moved("GOLDUSD", Decimal("2010.25"))
    assert engine_side.calls == ["move_stop"] and local.calls == []


async def test_the_engines_refusal_is_the_same_refusal_here(engine_side: EngineSide) -> None:
    port = EngineTrading(LocalSide(), _over_asgi())  # type: ignore[arg-type]
    with pytest.raises(TradeRefusal) as refused:
        await port.place_order(USER, uuid4())
    assert (refused.value.status, refused.value.code) == (409, "CARD_EXPIRED")


async def test_plain_reads_stay_on_the_api() -> None:
    local = LocalSide()
    port = EngineTrading(local, _refused(httpx.ConnectError))  # type: ignore[arg-type]
    assert await port.orders(USER, 10) == []
    assert local.calls == ["orders"]


async def test_engine_down_an_exit_runs_here_and_keeps_no_copy() -> None:
    local = LocalSide()
    port = EngineTrading(local, _refused(httpx.ConnectError))  # type: ignore[arg-type]
    await port.move_stop(USER, "GOLDUSD", Decimal("2010.25"))
    assert local.calls == ["move_stop"]
    assert local.host.sessions == {}  # dropped again: the engine owns sessions


async def test_engine_down_an_entry_fails_closed() -> None:
    local = LocalSide()
    port = EngineTrading(local, _refused(httpx.ConnectError))  # type: ignore[arg-type]
    with pytest.raises(ServiceError) as refused:
        await port.place_order(USER, uuid4())
    assert refused.value.status == 503 and local.calls == []


async def test_a_call_that_may_have_reached_the_engine_is_never_run_twice() -> None:
    local = LocalSide()
    port = EngineTrading(local, _refused(httpx.ReadTimeout))  # type: ignore[arg-type]
    with pytest.raises(ServiceError):
        await port.move_stop(USER, "GOLDUSD", Decimal("2010.25"))
    assert local.calls == []


async def test_a_balance_still_loads_with_the_engine_down() -> None:
    local = LocalSide()
    port = EngineTrading(local, _refused(httpx.ConnectError))  # type: ignore[arg-type]
    assert (await port.account(USER)).balance_paise == 100


async def test_standby_covers_the_stops_only_while_the_engine_is_gone() -> None:
    local = LocalSide()
    up = {"ok": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if not up["ok"]:
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(200, json={"ok": True})

    client = EngineBridgeClient(
        "http://127.0.0.1:9101", TOKEN, transport=httpx.MockTransport(handler)
    )
    port = EngineTrading(local, client)  # type: ignore[arg-type]
    await port.standby_pass()
    await port.standby_pass()
    assert local.calls == []  # two misses: a restart, not an outage
    await port.standby_pass()
    assert port.standby and local.calls == ["poll_sessions"]
    up["ok"] = True
    await port.standby_pass()
    assert not port.standby and local.host.sessions == {}  # handed back


def test_every_bridged_call_is_on_the_port_and_exits_have_a_way_out() -> None:
    for method in BRIDGED:
        assert callable(getattr(EngineTrading, method))
    assert EXIT_FALLBACK <= BRIDGED and READ_FALLBACK <= BRIDGED
    assert {"stop_everything", "close_position", "cancel_entry", "move_stop"} <= EXIT_FALLBACK
    assert not EXIT_FALLBACK & {"place_order", "build_card", "sized_card", "resume"}


def test_production_will_not_start_without_the_bridge() -> None:
    local = object()
    with pytest.raises(ConfigError, match="ENGINE_BRIDGE_TOKEN"):
        _trading_port(local, "prod", env={})
    assert _trading_port(local, "local", env={}) is local
    assert isinstance(
        _trading_port(local, "prod", env={"ENGINE_BRIDGE_TOKEN": TOKEN}), EngineTrading
    )


def test_the_token_goes_to_loopback_only_and_is_never_printed() -> None:
    with pytest.raises(ValueError, match="loopback"):
        engine_bridge_from_env(
            {"ENGINE_BRIDGE_TOKEN": TOKEN, "ENGINE_BRIDGE_URL": "http://10.0.0.5:9101"}
        )
    with pytest.raises(ValueError, match="32"):
        engine_bridge_from_env({"ENGINE_BRIDGE_TOKEN": "short"})
    client = engine_bridge_from_env({"ENGINE_BRIDGE_TOKEN": TOKEN})
    assert client is not None and TOKEN not in repr(client)
