"""The five STOP routes: auth, typed replies, the words he reads (S26, K5).

What the engine *does* is tested over real Postgres in
``services/engine/tests/pg/test_stop_service_pg.py``. What is tested here is the
surface: that a signed-out request gets nothing, that each reply is the typed
model, and - the part no engine test can cover - that the sentences are in
rupees and plain words, name no venue, and never claim something was sold.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from api_helpers import World
from trader_helpers import trader

from fortitude_api import trade_copy
from fortitude_engine.trading.models import (
    CloseAllOutcome,
    ClosePreviewView,
    HaltedOwner,
    ResumedView,
    StopReceiptView,
    StopStateView,
    TradeRefusal,
)

NOW = datetime(2026, 11, 24, 9, 30, tzinfo=UTC)
NAMING = re.compile(r"delta|binance|exchange", re.I)
RUN = UUID(int=11)
AGENT = UUID(int=12)


class FakeStop:
    """Records what the route asked for and returns what the engine would."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.refuse: TradeRefusal | None = None
        self.receipt = StopReceiptView(
            engaged_at=NOW,
            halted=(
                HaltedOwner(kind="strategy_run", owner_id=RUN, was="running"),
                HaltedOwner(kind="agent", owner_id=AGENT, was="live_auto"),
            ),
            cancelled_entries=("FT-1124-0001-E",),
            cancelled_cards=(str(UUID(int=13)),),
            kept_stops=("FT-1124-0002-S", "FT-1124-0002-T"),
            positions_kept=2,
            elapsed_ms=180,
        )
        self.state = StopStateView(stopped=False)
        self.preview = ClosePreviewView(
            token=UUID(int=99),
            issued_at=NOW,
            expires_at=NOW.replace(minute=31),
            result_paise=-250_000,
            per_position=(("Gold", -150_000), ("Silver", -100_000)),
        )
        self.outcome = CloseAllOutcome(positions_closed=2, result_paise=-250_000)

    def _maybe(self) -> None:
        if self.refuse is not None:
            raise self.refuse

    async def stop_state(self, user_id: UUID) -> StopStateView:
        self.calls.append(("stop_state", user_id))
        self._maybe()
        return self.state

    async def stop_everything(
        self, user_id: UUID, *, reason: str = "user_pressed_stop"
    ) -> StopReceiptView:
        self.calls.append(("stop_everything", reason))
        self._maybe()
        return self.receipt

    async def resume(self, user_id: UUID, owner_id: UUID | None = None) -> ResumedView:
        self.calls.append(("resume", owner_id))
        self._maybe()
        if owner_id is None:
            return ResumedView(resumed="user", owner_id=None, still_halted=2)
        return ResumedView(resumed="strategy_run", owner_id=owner_id, still_halted=1)

    async def close_all_preview(self, user_id: UUID) -> ClosePreviewView:
        self.calls.append(("close_all_preview", user_id))
        self._maybe()
        return self.preview

    async def close_all_execute(self, user_id: UUID, token: UUID) -> CloseAllOutcome:
        self.calls.append(("close_all_execute", token))
        self._maybe()
        return self.outcome


async def signed_in(world: World) -> tuple[Any, dict[str, str], FakeStop]:
    client, headers, _ = await trader(world)
    fake = FakeStop()
    world.ctx.trading = fake  # type: ignore[assignment]
    return client, headers, fake


ROUTES = [
    ("GET", "/v1/stop", None),
    ("POST", "/v1/stop", None),
    ("POST", "/v1/stop/resume", {}),
    ("POST", "/v1/stop/close-all/preview", None),
    ("POST", "/v1/stop/close-all", {"token": str(UUID(int=99))}),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
async def test_every_stop_route_needs_a_session(
    world: World, method: str, path: str, body: dict[str, Any] | None
) -> None:
    reply = await world.client.request(method, path, json=body)
    assert reply.status_code == 401, (method, path, reply.text)


async def test_stop_takes_no_body_and_returns_the_receipt(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/stop", headers=headers)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls == [("stop_everything", "user_pressed_stop")]
    assert body["message"] == trade_copy.STOP_DONE
    assert body["positions_kept"] == 2 and body["repeat"] is False
    assert [o["kind"] for o in body["halted"]] == ["strategy_run", "agent"]
    # The previous status travels to the client, because the resume button has
    # to be able to say what it will put back.
    assert [o["was"] for o in body["halted"]] == ["running", "live_auto"]
    assert body["kept_stops"] == ["FT-1124-0002-S", "FT-1124-0002-T"]


async def test_the_receipt_says_the_stops_are_kept_and_never_that_anything_sold(
    world: World,
) -> None:
    """The reason STOP is safe to press without a dialog has to be on the screen."""
    client, headers, _ = await signed_in(world)
    body = (await client.post("/v1/stop", headers=headers)).json()
    kept = body["kept_message"]
    assert kept is not None and "2 open trades keep their stops" in kept
    assert "closing is a separate choice" in kept
    text = str(body).lower()
    for banned in ("sold", "liquidat", "closed your"):
        assert banned not in text


async def test_one_open_trade_is_said_in_the_singular(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.receipt = StopReceiptView(
        engaged_at=NOW,
        halted=(),
        cancelled_entries=(),
        cancelled_cards=(),
        kept_stops=("FT-1124-0002-S",),
        positions_kept=1,
        elapsed_ms=12,
    )
    body = (await client.post("/v1/stop", headers=headers)).json()
    assert "1 open trade keeps its stops" in body["kept_message"]


async def test_nothing_running_says_so_and_still_pauses_new_trades(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.receipt = StopReceiptView(
        engaged_at=NOW,
        halted=(),
        cancelled_entries=(),
        cancelled_cards=(),
        kept_stops=(),
        positions_kept=0,
        elapsed_ms=8,
    )
    body = (await client.post("/v1/stop", headers=headers)).json()
    assert body["message"] == trade_copy.STOP_NOTHING_RUNNING
    assert "New trades are paused all the same" in body["message"]
    assert body["kept_message"] is None


async def test_a_second_tap_says_nothing_changed(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.receipt = StopReceiptView(
        engaged_at=NOW,
        halted=(),
        cancelled_entries=(),
        cancelled_cards=(),
        kept_stops=(),
        positions_kept=1,
        elapsed_ms=4,
        repeat=True,
    )
    body = (await client.post("/v1/stop", headers=headers)).json()
    assert body["repeat"] is True
    assert body["message"] == trade_copy.STOP_ALREADY


async def test_a_platform_halt_never_tells_him_why(world: World) -> None:
    """Z1: the reason on the row can name an incident. His screen gets ours."""
    client, headers, fake = await signed_in(world)
    fake.state = StopStateView(stopped=True, by_platform=True)
    body = (await client.get("/v1/stop", headers=headers)).json()
    assert body["stopped"] and body["by_platform"]
    assert body["message"] == trade_copy.STOP_BY_PLATFORM
    assert body["receipt"] is None


async def test_the_state_carries_the_live_receipt_so_a_reload_still_shows_it(
    world: World,
) -> None:
    client, headers, fake = await signed_in(world)
    fake.state = StopStateView(stopped=True, receipt=fake.receipt)
    body = (await client.get("/v1/stop", headers=headers)).json()
    assert body["stopped"] and not body["by_platform"]
    assert body["receipt"]["positions_kept"] == 2
    assert len(body["receipt"]["halted"]) == 2


async def test_resume_with_no_owner_lifts_his_own_pause(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/stop/resume", headers=headers, json={})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls[-1] == ("resume", None)
    assert body["resumed"] == "user" and body["message"] == trade_copy.RESUMED_USER


async def test_resume_of_one_owner_says_the_rest_stay_paused(world: World) -> None:
    client, headers, fake = await signed_in(world)
    body = (
        await client.post("/v1/stop/resume", headers=headers, json={"owner_id": str(RUN)})
    ).json()
    assert fake.calls[-1] == ("resume", RUN)
    assert body["resumed"] == "strategy_run" and body["still_halted"] == 1
    assert "one at a time" in body["message"]


async def test_a_malformed_owner_id_is_the_same_answer_as_an_unknown_one(
    world: World,
) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/stop/resume", headers=headers, json={"owner_id": "nonsense"})
    assert reply.status_code == 404
    assert reply.json()["error"]["message"] == trade_copy.NOT_HALTED
    assert not any(c[0] == "resume" for c in fake.calls)  # never reached the engine


async def test_the_preview_shows_the_rupee_result_and_closes_nothing(world: World) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/stop/close-all/preview", headers=headers)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["token"] == str(UUID(int=99))
    assert body["result_paise"] == -250_000
    assert [r["key"] for r in body["per_position"]] == ["Gold", "Silver"]
    assert "2,500" in body["message"]  # rupees, not paise, in front of him
    assert not any(c[0] == "close_all_execute" for c in fake.calls)


async def test_a_blocked_preview_offers_no_token_to_confirm(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.preview = ClosePreviewView(
        token=UUID(int=0),
        issued_at=NOW,
        expires_at=NOW.replace(minute=31),
        result_paise=0,
        per_position=(),
        blocked="stale_price",
    )
    body = (await client.post("/v1/stop/close-all/preview", headers=headers)).json()
    assert body["token"] is None
    assert body["blocked"] == "stale_price"
    assert body["message"] == trade_copy.CLOSE_ALL_STALE_PRICE
    assert "Nothing was closed" in body["message"]


async def test_no_open_trades_says_there_is_nothing_to_close(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.preview = ClosePreviewView(
        token=UUID(int=0),
        issued_at=NOW,
        expires_at=NOW.replace(minute=31),
        result_paise=0,
        per_position=(),
    )
    body = (await client.post("/v1/stop/close-all/preview", headers=headers)).json()
    assert body["token"] is None and body["message"] == trade_copy.CLOSE_ALL_NOTHING


async def test_close_all_confirms_against_the_token_and_reports_the_result(
    world: World,
) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post(
        "/v1/stop/close-all", headers=headers, json={"token": str(UUID(int=99))}
    )
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert fake.calls[-1] == ("close_all_execute", UUID(int=99))
    assert body["positions_closed"] == 2
    assert "Closed 2 trades" in body["message"] and "2,500" in body["message"]


async def test_a_token_we_never_issued_is_refused_before_the_engine_is_asked(
    world: World,
) -> None:
    client, headers, fake = await signed_in(world)
    reply = await client.post("/v1/stop/close-all", headers=headers, json={"token": "not-a-uuid"})
    assert reply.status_code == 409
    assert reply.json()["error"]["message"] == trade_copy.CLOSE_ALL_MOVED
    assert not any(c[0] == "close_all_execute" for c in fake.calls)


async def test_a_refusal_from_the_engine_reaches_him_as_its_own_sentence(
    world: World,
) -> None:
    client, headers, fake = await signed_in(world)
    fake.refuse = TradeRefusal(409, "CLOSE_ALL_STALE", trade_copy.CLOSE_ALL_MOVED)
    reply = await client.post(
        "/v1/stop/close-all", headers=headers, json={"token": str(UUID(int=99))}
    )
    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "close_all_stale"
    assert reply.json()["error"]["message"] == trade_copy.CLOSE_ALL_MOVED


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
async def test_no_stop_reply_names_the_venue(
    world: World, method: str, path: str, body: dict[str, Any] | None
) -> None:
    """Rule 9, on the screen a frightened trader is looking at."""
    client, headers, _ = await signed_in(world)
    reply = await client.request(method, path, headers=headers, json=body)
    assert reply.status_code == 200, reply.text
    assert not NAMING.search(reply.text), reply.text


async def test_the_routes_are_declared_with_typed_models(world: World) -> None:
    """A dict reply would still serialise; the generated client would not type it."""
    from fortitude_api.main import create_app

    schema = create_app().openapi()
    expected = {
        ("get", "/v1/stop"): "StopStateOut",
        ("post", "/v1/stop"): "StopReceiptOut",
        ("post", "/v1/stop/resume"): "ResumedOut",
        ("post", "/v1/stop/close-all/preview"): "ClosePreviewOut",
        ("post", "/v1/stop/close-all"): "CloseAllOut",
    }
    for (method, path), model in expected.items():
        op = schema["paths"][path][method]
        ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        assert ref.endswith(f"/{model}"), (path, ref)


async def test_stop_is_reachable_without_finishing_onboarding(world: World) -> None:
    """A safety control that can be refused is not one.

    Every other trade route calls ``_gate`` and answers 403 until onboarding is
    done. STOP, resume and close-all deliberately do not: a halt and an exit
    are never gated (rule 11), and someone half way through setup who somehow
    has exposure must still be able to stop it.
    """
    world.store.add_user(email="half@example.com", role="trader")
    from trader_helpers import sign_in  # local: only this test needs it

    headers = await sign_in(world, world.client, "half@example.com")
    world.ctx.trading = FakeStop()  # type: ignore[assignment]
    reply = await world.client.post("/v1/stop", headers=headers)
    assert reply.status_code == 200, reply.text
    # And the contrast: a route that opens a position is still gated.
    card = await world.client.post(
        "/v1/cards",
        headers=headers,
        json={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000},
    )
    assert card.status_code == 403, card.text
