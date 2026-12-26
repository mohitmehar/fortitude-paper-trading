"""The four exit routes: close one trade, its preview, move its stop, cancel an entry.

What the engine does is tested over real Postgres in
``services/engine/tests/pg/test_exit_routes_pg.py``. What is tested here is the
surface: auth, typed replies, that a stop cannot be removed through the api,
that the close is said in rupees first, that no reply names the venue, and that
none of the four is gated on onboarding (rule 11).
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from api_helpers import World
from trader_helpers import trader

from fortitude_api import trade_copy
from fortitude_engine.trading.models import (
    ClosePositionPreview,
    EntryCancelled,
    PositionClosed,
    StopMoved,
    StopPreview,
    TradeRefusal,
)

NAMING = re.compile(r"delta|binance|exchange", re.I)
D = Decimal


def _preview(**kw: Any) -> StopPreview:
    base: dict[str, Any] = {
        "symbol": "XAUUSD",
        "display_name": "Gold",
        "stop_price": D("1985"),
        "previous_stop_price": D("1990"),
        "direction": "widened",
        "loss_at_stop_paise": -450_000,
        "at_risk_paise": 391_000,
        "previous_at_risk_paise": 50_000,
        "allowed": True,
    }
    base.update(kw)
    return StopPreview(**base)


class FakeExits:
    """Records what the route asked for and returns what the engine would."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.refuse: TradeRefusal | None = None
        self.preview = ClosePositionPreview(
            symbol="XAUUSD",
            display_name="Gold",
            side="long",
            contracts=3,
            price=D("2000.00"),
            result_paise=-125_050,
            price_age_seconds=2,
            stale=False,
        )
        self.closed = PositionClosed(
            symbol="XAUUSD",
            display_name="Gold",
            client_order_id="FT-1124-0007-C",
            result_paise=-125_050,
            still_open=0,
        )
        self.moved = StopMoved(
            symbol="XAUUSD",
            display_name="Gold",
            stop_client_order_id="FT-1124-0005-S",
            stop_price=D("1995"),
            previous_stop_price=D("1990"),
            direction="tightened",
            loss_at_stop_paise=-150_000,
            previous_loss_at_stop_paise=-300_000,
        )
        self.preview_stop = _preview()
        self.cancelled = EntryCancelled(
            client_order_id="FT-1124-0004-E",
            display_name="Gold",
            filled_contracts=0,
            size_contracts=3,
        )

    def _maybe(self) -> None:
        if self.refuse is not None:
            raise self.refuse

    async def close_position_preview(self, user_id: UUID, symbol: str) -> ClosePositionPreview:
        self.calls.append(("close_position_preview", symbol))
        self._maybe()
        return self.preview

    async def close_position(self, user_id: UUID, symbol: str) -> PositionClosed:
        self.calls.append(("close_position", symbol))
        self._maybe()
        return self.closed

    async def move_stop(self, user_id: UUID, symbol: str, stop: Decimal) -> StopMoved:
        self.calls.append(("move_stop", (symbol, stop)))
        self._maybe()
        return self.moved

    async def stop_preview(self, user_id: UUID, symbol: str, stop: Decimal) -> StopPreview:
        self.calls.append(("stop_preview", (symbol, stop)))
        self._maybe()
        return self.preview_stop

    async def cancel_entry(self, user_id: UUID, client_order_id: str) -> EntryCancelled:
        self.calls.append(("cancel_entry", client_order_id))
        self._maybe()
        return self.cancelled


async def signed_in(world: World) -> tuple[Any, dict[str, str], FakeExits]:
    client, headers, _ = await trader(world)
    fake = FakeExits()
    world.ctx.trading = fake  # type: ignore[assignment]
    return client, headers, fake


ROUTES = [
    ("GET", "/v1/positions/XAUUSD/close-preview", None),
    ("POST", "/v1/positions/XAUUSD/close", None),
    ("POST", "/v1/positions/XAUUSD/stop", {"stop": "1995"}),
    ("POST", "/v1/orders/FT-1124-0004-E/cancel", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
async def test_every_exit_route_needs_a_session(
    world: World, method: str, path: str, body: dict[str, Any] | None
) -> None:
    reply = await world.client.request(method, path, json=body)
    assert reply.status_code == 401, (method, path, reply.text)


async def test_the_preview_says_the_rupee_result_first(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.get("/v1/positions/XAUUSD/close-preview", headers=headers)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls == [("close_position_preview", "XAUUSD")]
    assert body["result_paise"] == -125_050
    assert "1,250.50" in body["message"]  # rupees, not paise, in front of him
    # Rule 1: contracts and dollars sit behind a tap, not in the sentence.
    assert "$" not in body["message"] and "contract" not in body["message"].lower()
    assert {d["key"] for d in body["details"]} == {"Contracts", "Closing price"}


async def test_a_stale_preview_says_its_age_and_still_offers_the_close(world: World) -> None:
    """Rule 11: an old price is reported, never obeyed."""
    client, headers, fake = await signed_in(world)
    fake.preview = ClosePositionPreview(
        symbol="XAUUSD",
        display_name="Gold",
        side="long",
        contracts=3,
        price=D("2000.00"),
        result_paise=-125_050,
        price_age_seconds=45,
        stale=True,
    )
    body = (await client.get("/v1/positions/XAUUSD/close-preview", headers=headers)).json()
    assert body["stale"] is True and body["result_paise"] == -125_050
    assert "45 seconds old" in body["message"] and "You can still close" in body["message"]


async def test_no_book_withholds_the_figure_but_not_the_close(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.preview = ClosePositionPreview(
        symbol="XAUUSD",
        display_name="Gold",
        side="long",
        contracts=3,
        price=None,
        result_paise=None,
        price_age_seconds=2,
        stale=False,
    )
    body = (await client.get("/v1/positions/XAUUSD/close-preview", headers=headers)).json()
    assert body["result_paise"] is None
    assert body["message"] == trade_copy.CLOSE_ONE_NO_BOOK


async def test_closing_reports_the_result_in_rupees(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/positions/XAUUSD/close", headers=headers)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls == [("close_position", "XAUUSD")]
    assert body["order_id"] == "FT-1124-0007-C" and body["still_open"] == 0
    assert body["message"].startswith("Closed.") and "1,250.50" in body["message"]


async def test_a_part_close_says_the_rest_keeps_its_stop(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.closed = PositionClosed(
        symbol="XAUUSD",
        display_name="Gold",
        client_order_id="FT-1124-0007-C",
        result_paise=-40_000,
        still_open=1,
    )
    body = (await client.post("/v1/positions/XAUUSD/close", headers=headers)).json()
    assert body["still_open"] == 1
    assert body["message"].startswith("Part closed.")
    assert "400" in body["message"] and "still open, with its stop" in body["message"]


async def test_moving_the_stop_says_what_it_would_now_cost(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/positions/XAUUSD/stop", headers=headers, json={"stop": "1995"})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls == [("move_stop", ("XAUUSD", D("1995")))]
    assert body["direction"] == "tightened" and body["stop_price"] == "1995"
    assert body["order_id"] == "FT-1124-0005-S"
    assert "1,500" in body["message"]


async def test_widening_says_so_against_the_figure_before(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.moved = StopMoved(
        symbol="XAUUSD",
        display_name="Gold",
        stop_client_order_id="FT-1124-0005-S",
        stop_price=D("1985"),
        previous_stop_price=D("1990"),
        direction="widened",
        loss_at_stop_paise=-450_000,
        previous_loss_at_stop_paise=-300_000,
    )
    body = (
        await client.post("/v1/positions/XAUUSD/stop", headers=headers, json={"stop": "1985"})
    ).json()
    assert body["direction"] == "widened"
    assert "further from the price" in body["message"]
    assert "4,500" in body["message"] and "3,000" in body["message"]


async def test_the_reply_carries_the_rupees_at_risk_before_and_after(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.moved = StopMoved(
        symbol="XAUUSD",
        display_name="Gold",
        stop_client_order_id="FT-1124-0005-S",
        stop_price=D("1995"),
        previous_stop_price=D("1990"),
        direction="tightened",
        loss_at_stop_paise=-150_000,
        previous_loss_at_stop_paise=-300_000,
        at_risk_paise=40_300,
        previous_at_risk_paise=49_100,
    )
    body = (
        await client.post("/v1/positions/XAUUSD/stop", headers=headers, json={"stop": "1995"})
    ).json()
    assert body["at_risk_paise"] == 40_300 and body["previous_at_risk_paise"] == 49_100


async def test_a_widen_over_his_limit_is_refused_in_one_rupee_sentence(world: World) -> None:
    client, headers, fake = await signed_in(world)
    sentence = "That stop would risk ₹3,905 on this trade; your limit is ₹500."
    fake.refuse = TradeRefusal(422, "STOP_MOVE_BLOCKED", sentence)
    reply = await client.post("/v1/positions/XAUUSD/stop", headers=headers, json={"stop": "3000"})
    assert reply.status_code == 422
    error = reply.json()["error"]
    assert error["message"] == sentence and error["code"] == "stop_move_blocked"


@pytest.mark.parametrize(
    "body",
    [{}, {"stop": None}, {"stop": ""}, {"stop": "0"}, {"stop": "-5"}, {"stop": "abc"}],
)
async def test_a_stop_cannot_be_removed_or_emptied(world: World, body: dict[str, Any]) -> None:
    """Rule 2 and spec 04 test 3: removing the stop is rejected by the api."""
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/positions/XAUUSD/stop", headers=headers, json=body)
    assert reply.status_code == 422, reply.text
    assert not fake.calls  # never reached the engine


async def test_a_refused_move_reaches_him_as_its_own_sentence(world: World) -> None:
    client, headers, fake = await signed_in(world)
    sentence = "A stop for a buy must be below the price. Your stop was not moved."
    fake.refuse = TradeRefusal(422, "STOP_ON_WRONG_SIDE", sentence)
    reply = await client.post("/v1/positions/XAUUSD/stop", headers=headers, json={"stop": "2005"})
    assert reply.status_code == 422
    assert reply.json()["error"]["message"] == sentence


async def test_cancelling_an_entry_says_nothing_was_bought(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/orders/FT-1124-0004-E/cancel", headers=headers)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls == [("cancel_entry", "FT-1124-0004-E")]
    assert body["message"] == trade_copy.ENTRY_CANCELLED


async def test_a_part_filled_cancel_says_the_filled_part_keeps_its_stop(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.cancelled = EntryCancelled(
        client_order_id="FT-1124-0004-E",
        display_name="Gold",
        filled_contracts=1,
        size_contracts=3,
    )
    body = (await client.post("/v1/orders/FT-1124-0004-E/cancel", headers=headers)).json()
    assert body["message"] == trade_copy.ENTRY_REST_CANCELLED


async def test_a_malformed_order_id_never_reaches_the_engine(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/orders/not%20an%20id;drop/cancel", headers=headers)
    assert reply.status_code in (404, 422), reply.text
    assert not fake.calls


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
async def test_no_exit_reply_names_the_venue(
    world: World, method: str, path: str, body: dict[str, Any] | None
) -> None:
    """Rule 9."""
    client, headers, _ = await signed_in(world)
    reply = await client.request(method, path, headers=headers, json=body)
    assert reply.status_code == 200, reply.text
    assert not NAMING.search(reply.text), reply.text


async def test_the_sentences_name_no_venue() -> None:
    for name in dir(trade_copy):
        value = getattr(trade_copy, name)
        if isinstance(value, str):
            assert not NAMING.search(value), name


async def test_the_routes_are_declared_with_typed_models(world: World) -> None:
    from fortitude_api.main import create_app

    schema = create_app().openapi()
    expected = {
        ("get", "/v1/positions/{symbol}/close-preview"): "ClosePositionPreviewOut",
        ("post", "/v1/positions/{symbol}/close"): "PositionClosedOut",
        ("post", "/v1/positions/{symbol}/stop"): "StopMovedOut",
        ("get", "/v1/positions/{symbol}/stop-preview"): "StopPreviewOut",
        ("post", "/v1/orders/{order_id}/cancel"): "EntryCancelledOut",
    }
    for (method, path), model in expected.items():
        op = schema["paths"][path][method]
        ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        assert ref.endswith(f"/{model}"), (path, ref)


async def test_exits_are_reachable_without_finishing_onboarding(world: World) -> None:
    """Rule 11: nothing blocks a cancel, a stop or a reduce-only close."""
    world.store.add_user(email="half-exit@example.com", role="trader")
    from trader_helpers import sign_in

    headers = await sign_in(world, world.client, "half-exit@example.com")
    world.ctx.trading = FakeExits()  # type: ignore[assignment]
    for method, path, body in ROUTES:
        reply = await world.client.request(method, path, headers=headers, json=body)
        assert reply.status_code == 200, (path, reply.text)


# --- the stop preview, and whole rupees in every stop sentence ---------------


async def test_the_stop_preview_prices_the_stop_and_moves_nothing(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.get("/v1/positions/XAUUSD/stop-preview?stop=1985", headers=headers)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls == [("stop_preview", ("XAUUSD", D("1985")))]
    assert body["allowed"] is True and body["message"] is None
    assert body["at_risk_paise"] == 391_000 and body["previous_at_risk_paise"] == 50_000
    assert body["loss_at_stop_paise"] == -450_000 and body["direction"] == "widened"


async def test_the_stop_preview_says_the_refusal_before_he_confirms(world: World) -> None:
    client, headers, fake = await signed_in(world)
    sentence = "That stop would risk ₹3,910 on this trade; your limit is ₹500."
    fake.preview_stop = _preview(allowed=False, refusal_code="STOP_MOVE_BLOCKED", refusal=sentence)
    body = (await client.get("/v1/positions/XAUUSD/stop-preview?stop=1985", headers=headers)).json()
    assert body["allowed"] is False and body["message"] == sentence
    assert body["refusal_code"] == "STOP_MOVE_BLOCKED"
    assert not NAMING.search(body["message"])


@pytest.mark.parametrize("stop", ["", "0", "-5", "abc"])
async def test_the_stop_preview_needs_a_price(world: World, stop: str) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.get(f"/v1/positions/XAUUSD/stop-preview?stop={stop}", headers=headers)
    assert reply.status_code == 422
    assert fake.calls == []


async def test_the_stop_preview_needs_a_session(world: World) -> None:
    reply = await world.client.get("/v1/positions/XAUUSD/stop-preview?stop=1985")
    assert reply.status_code == 401


async def test_stop_sentences_are_whole_rupees_rounded_against_him(world: World) -> None:
    """A tester saw "-Rs 589.37": a stop sentence says whole rupees, a loss rounded up."""
    client, headers, fake = await signed_in(world)
    fake.moved = StopMoved(
        symbol="XAUUSD",
        display_name="Gold",
        stop_client_order_id="FT-1124-0005-S",
        stop_price=D("1985"),
        previous_stop_price=D("1990"),
        direction="widened",
        loss_at_stop_paise=-58_937,
        previous_loss_at_stop_paise=-30_012,
    )
    body = (
        await client.post("/v1/positions/XAUUSD/stop", headers=headers, json={"stop": "1985"})
    ).json()
    assert "₹590" in body["message"] and "₹301" in body["message"]
    assert not re.search(r"₹[\d,]+\.\d", body["message"])
