"""The seven trade routes: auth, typed responses, honest odds, rule 9, refusals.

The port is a double that builds real engine results (a real card from the real
card builder), so what the routes shape is what production shapes. What the
engine does with a database is tested in ``services/engine/tests/pg``.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from api_helpers import World
from trader_helpers import trader

from fortitude_api import trade_copy
from fortitude_api.main import create_app
from fortitude_core.money import Paise
from fortitude_engine.risk.cardbuild import build_card
from fortitude_engine.testing import TEST_USER, context_for, spec_for
from fortitude_engine.trading.models import (
    AccountView,
    CandleBar,
    CandlesResult,
    CardResult,
    InstrumentView,
    LeverageContext,
    LeverageLevelView,
    OrderView,
    PlaceResult,
    PositionView,
    SizedCard,
    TradeRefusal,
)
from fortitude_engine.trading.sizing import distance_pct, stop_for_position, target_from_multiple
from fortitude_engine.trading.stopodds import DailyBar, StopOdds, count_stop_odds

D = Decimal
NOW = datetime(2026, 11, 24, 9, 30, tzinfo=UTC)
NAMING = re.compile(r"delta|binance|exchange", re.I)


class FakeTrading:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.bars: list[DailyBar] = []
        self.refuse: TradeRefusal | None = None
        self.modes: list[str] = []
        self.entries: list[Decimal | None] = []
        self.held: list[PositionView] | None = None
        self.acct = AccountView(2_500_000, 2_450_000, 12_000, 2_462_000, 300_000, 2_162_000, 1)

    def _maybe(self) -> None:
        if self.refuse is not None:
            raise self.refuse

    async def instruments(self, user_id: UUID) -> list[InstrumentView]:
        self._maybe()
        return [
            InstrumentView(
                "GOLD",
                "Gold",
                D("0.01"),
                D("0.05"),
                1,
                D("0.0005"),
                D("0.0002"),
                D(5),
                8,
                "gold_24x5",
                False,
                NOW + timedelta(days=2),
                None,
                D("2000.25"),
                1,
                D("0.0001"),
                16_802_100,
            )
        ]

    async def candles(
        self, user_id: UUID, symbol: str, interval: str, range_: str
    ) -> CandlesResult:
        self._maybe()
        bars = (CandleBar(NOW, D(1), D(2), D(1), D(2), D(3)),) if symbol == "GOLD" else ()
        return CandlesResult(symbol, interval, range_, "ok" if bars else "no_data", bars)

    async def stop_odds(self, user_id: UUID, symbol: str, stop_pct: Decimal, days: int) -> StopOdds:
        self._maybe()
        return count_stop_odds(self.bars, stop_pct=stop_pct, days=days, now=NOW)

    async def build_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int | None,
        leverage: int | None,
        target: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
    ) -> CardResult:
        self._maybe()
        self.calls.append(("build_card", (symbol, side, stop, risk_paise, leverage)))
        self.modes.append(margin_mode)
        self.entries.append(entry)
        spec = spec_for("GOLD")
        ctx = context_for(spec)
        built = build_card(
            user_id=TEST_USER,
            side=side,
            entry=entry or D("2000"),
            stop=stop,
            target=target,
            asked_loss_paise=Paise(risk_paise or 50_000),
            leverage=D(leverage or 3),
            ctx=ctx,
            signal_key="t",
            hold_days=hold_days,
            margin_mode=margin_mode,
            set_price=entry is not None,
            marketable=entry is None or entry >= D("2000.5"),
        )
        return CardResult(
            card_id=uuid4(),
            symbol="GOLD",
            display_name="Gold",
            side=side,
            figures=built.figures,
            allowed=built.allowed,
            approvable=built.decision.approvable,
            block_message=built.decision.message,
            block_codes=built.decision.codes,
            checks=built.decision.results,
            nearest_size=built.nearest_size,
            asked_loss_paise=risk_paise or 50_000,
            leverage_chosen_by_code=leverage is None,
            expires_at=NOW + timedelta(minutes=10),
            mark=D("2000"),
            mark_age_seconds=1,
            gap_close_at=None,
            market_open=True,
            next_open_utc=None,
            order_type="market" if entry is None else "limit",
            rests=entry is not None and entry < D("2000.5"),
        )

    async def sized_card(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        capital_paise: int,
        leverage: int,
        target_multiple: Decimal,
        hold_days: Decimal = Decimal(1),
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
        odds_days: int = 90,
    ) -> SizedCard:
        self._maybe()
        self.calls.append(("sized_card", (symbol, side, capital_paise, leverage, target_multiple)))
        # As the engine does: the stop from the limit (Rs 500 here) on capital x
        # leverage, the target a multiple of that distance.
        at = entry or D("2000")
        stop = stop_for_position(
            entry=at,
            side=side,
            risk_paise=50_000,
            position_paise=capital_paise * leverage,
            tick=D("0.05"),
        )
        assert stop is not None
        target = target_from_multiple(
            entry=at, stop=stop, side=side, multiple=target_multiple, tick=D("0.05")
        )
        card = await self.build_card(
            user_id,
            symbol=symbol,
            side=side,
            stop=stop,
            risk_paise=None,
            leverage=leverage,
            target=target,
            entry=entry,
        )
        stop_pct = distance_pct(at, stop)
        target_pct = distance_pct(at, target)
        return SizedCard(
            card=card,
            capital_paise=capital_paise,
            leverage=leverage,
            position_paise=capital_paise * leverage,
            target_multiple=target_multiple,
            stop_pct=stop_pct,
            target_pct=target_pct,
            stop_odds=await self.stop_odds(user_id, symbol, stop_pct, odds_days),
            target_odds=await self.stop_odds(user_id, symbol, target_pct, odds_days),
        )

    async def leverage_context(
        self,
        user_id: UUID,
        *,
        symbol: str,
        side: Literal["long", "short"],
        stop: Decimal,
        risk_paise: int,
        margin_mode: Literal["isolated", "cross"] = "isolated",
        entry: Decimal | None = None,
        hold_days: Decimal = Decimal(1),
    ) -> LeverageContext:
        self._maybe()
        self.calls.append(("leverage_context", (symbol, side, stop, risk_paise, entry)))
        levels = tuple(
            LeverageLevelView(
                level=n,
                margin_paise=1_000_000 // n,
                forced_close_pct=D(100) / D(n),
                allowed=n <= 3,
                reason=None if n <= 3 else "The forced close would sit too close to your stop.",
                is_default=n == 1,
            )
            for n in range(1, 6)
        )
        return LeverageContext("GOLD", side, margin_mode, 7, levels)

    async def account(self, user_id: UUID) -> AccountView:
        self._maybe()
        self.calls.append(("account", None))
        return self.acct

    async def place_order(self, user_id: UUID, card_id: UUID) -> PlaceResult:
        self._maybe()
        self.calls.append(("place_order", card_id))
        return PlaceResult(
            card_id, True, None, None, "FT-1124-0001", "FT-1124-0001-S", None, True, 5, D("2000.5")
        )

    async def positions(self, user_id: UUID) -> list[PositionView]:
        self._maybe()
        if self.held is not None:
            return self.held
        return [
            PositionView(
                "GOLD",
                "Gold",
                "long",
                5,
                D("2000.5"),
                D("2001"),
                1,
                4_200,
                0,
                D(3),
                D("1000000"),
                D("1500"),
                D("1990"),
                None,
                True,
                NOW,
            )
        ]

    async def orders(self, user_id: UUID, limit: int) -> list[OrderView]:
        self._maybe()
        return [
            OrderView(
                "FT-1124-0001",
                "GOLD",
                "Gold",
                "entry",
                "long",
                "limit",
                5,
                5,
                D("2000.5"),
                None,
                "protected",
                None,
                NOW,
            )
        ]


async def signed_in(world: World) -> tuple[Any, dict[str, str], FakeTrading]:
    client, headers, _ = await trader(world)
    fake = FakeTrading()
    world.ctx.trading = fake
    return client, headers, fake


ROUTES = [
    ("GET", "/v1/instruments", None),
    ("GET", "/v1/instruments/GOLD/candles", None),
    ("GET", "/v1/instruments/GOLD/stop-odds?stop_pct=1", None),
    ("POST", "/v1/cards", {"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000}),
    ("POST", "/v1/orders", {"card_id": str(uuid4())}),
    ("POST", "/v1/cards/sized", {"symbol": "GOLD", "side": "long"}),
    ("GET", "/v1/positions", None),
    ("GET", "/v1/orders", None),
    ("GET", "/v1/account", None),
    ("GET", "/v1/leverage/context?symbol=GOLD&side=long&stop=1990&risk_paise=50000", None),
]


async def test_every_route_needs_a_signed_in_session(world: World) -> None:
    for method, path, body in ROUTES:
        r = await world.client.request(method, path, json=body)
        assert r.status_code == 401, (method, path)


async def test_the_posts_need_the_csrf_header(world: World) -> None:
    client, _, _ = await signed_in(world)
    for method, path, body in ROUTES:
        if method == "POST":
            r = await client.post(path, json=body)
            assert r.status_code == 403, path


async def test_unwired_trading_says_so_rather_than_inventing_an_answer(world: World) -> None:
    client, _, _ = await trader(world)
    r = await client.get("/v1/instruments")
    assert r.status_code == 503
    assert "stops are still in place" in r.json()["error"]["message"]


async def test_no_route_returns_an_untyped_dict() -> None:
    schema = create_app().openapi()
    paths = [
        "/v1/instruments",
        "/v1/instruments/{symbol}/candles",
        "/v1/instruments/{symbol}/stop-odds",
        "/v1/cards",
        "/v1/orders",
        "/v1/positions",
    ]
    for path in paths:
        for op in schema["paths"][path].values():
            body = op["responses"]["200"]["content"]["application/json"]["schema"]
            assert "$ref" in body, path
            component = schema["components"]["schemas"][body["$ref"].split("/")[-1]]
            assert component.get("additionalProperties") is False, path


async def test_instruments_and_candles(world: World) -> None:
    client, _, _ = await signed_in(world)
    b = (await client.get("/v1/instruments")).json()
    gold = b["instruments"][0]
    assert gold["symbol"] == "GOLD" and gold["contract_value"] == "0.01"
    assert gold["market_open"] is False and gold["shut_note"].startswith("Shut for new trades")
    c = (await client.get("/v1/instruments/GOLD/candles?interval=5m&range=5d")).json()
    assert c["status"] == "ok" and c["candles"][0]["close"] == "2"
    empty = (await client.get("/v1/instruments/SILVER/candles")).json()
    assert empty["status"] == "no_data" and empty["candles"] == []
    assert (await client.get("/v1/instruments/GOLD/candles?interval=2m")).status_code == 422


async def test_stop_odds_with_no_history_is_a_typed_not_enough_answer(world: World) -> None:
    client, _, fake = await signed_in(world)
    b = (await client.get("/v1/instruments/GOLD/stop-odds?stop_pct=1&days=90")).json()
    assert b["status"] == "not_enough_history" and b["days_found"] == 0
    assert b["hit_long"] is None and b["hit_short"] is None and b["message"]
    fake.bars = [DailyBar(NOW - timedelta(days=i + 1), D(100), D(101), D(99)) for i in range(60)]
    b = (await client.get("/v1/instruments/GOLD/stop-odds?stop_pct=1&days=90")).json()
    assert b["status"] == "not_enough_history" and b["days_found"] == 60
    fake.bars = [DailyBar(NOW - timedelta(days=i + 1), D(100), D(101), D(99)) for i in range(90)]
    b = (await client.get("/v1/instruments/GOLD/stop-odds?stop_pct=1&days=90")).json()
    assert (b["status"], b["hit_long"], b["hit_short"]) == ("ok", 90, 90)
    assert (await client.get("/v1/instruments/GOLD/stop-odds?stop_pct=abc")).status_code == 422


async def test_a_card_carries_every_figure_a_screen_shows(world: World) -> None:
    client, h, fake = await signed_in(world)
    r = await client.post(
        "/v1/cards",
        headers=h,
        json={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000, "leverage": 5},
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["allowed"] is True and b["contracts"] > 0 and b["title"] == "Gold, up"
    assert b["max_loss_paise"] % 100 == 0 and isinstance(b["max_loss_paise"], int)
    assert (
        b["safety_line"].startswith("A forced close would hit")
        and "below entry" in b["safety_line"]
    )
    assert {c["id"] for c in b["checks"]} >= {1, 2, 3, 4, 5}
    assert b["expires_in_seconds"] >= 0
    assert fake.calls == [("build_card", ("GOLD", "long", D("1990"), 50000, 5))]


async def test_a_blocked_card_comes_back_with_one_sentence_and_not_allowed(world: World) -> None:
    client, h, _ = await signed_in(world)
    r = await client.post(
        "/v1/cards",
        headers=h,
        json={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 10},
    )
    b = r.json()
    assert b["allowed"] is False and b["block_reason"]


async def test_a_wrong_side_stop_is_refused_by_the_builder_not_the_route(world: World) -> None:
    client, h, fake = await signed_in(world)
    fake.refuse = TradeRefusal(422, "STOP_WRONG_SIDE", "A stop for a buy must be below the price.")
    r = await client.post(
        "/v1/cards",
        headers=h,
        json={"symbol": "GOLD", "side": "long", "stop": "2010", "risk_paise": 1},
    )
    assert r.status_code == 422 and "below the price" in r.json()["error"]["message"]


async def test_card_input_is_validated(world: World) -> None:
    client, h, _ = await signed_in(world)
    for bad in (
        {"symbol": "GOLD", "side": "buy", "stop": "1", "risk_paise": 1},
        {"symbol": "GOLD", "side": "long", "stop": "1", "leverage": 6},
        {"symbol": "GOLD", "side": "long", "stop": "-1", "risk_paise": 1},
        {"symbol": "GOLD", "side": "long", "stop": "1", "risk_paise": 1, "extra": 1},
    ):
        assert (await client.post("/v1/cards", headers=h, json=bad)).status_code == 422, bad


async def test_placing_an_order_goes_to_the_port_and_nowhere_else(world: World) -> None:
    client, h, fake = await signed_in(world)
    cid = uuid4()
    r = await client.post("/v1/orders", headers=h, json={"card_id": str(cid)})
    b = r.json()
    assert r.status_code == 200 and b["placed"] and b["protected"] and b["stop_order_id"]
    assert fake.calls == [("place_order", cid)]
    assert (
        await client.post("/v1/orders", headers=h, json={"card_id": "x" * 36})
    ).status_code == 422


async def test_an_expired_card_is_a_409_with_a_sentence(world: World) -> None:
    client, h, fake = await signed_in(world)
    fake.refuse = TradeRefusal(409, "CARD_EXPIRED", "This card expired. Build a new one.")
    r = await client.post("/v1/orders", headers=h, json={"card_id": str(uuid4())})
    assert r.status_code == 409 and r.json()["error"]["code"] == "card_expired"


async def test_positions_and_orders(world: World) -> None:
    client, _, _ = await signed_in(world)
    p = (await client.get("/v1/positions")).json()["positions"][0]
    assert p["protected"] is True and p["unrealised_paise"] == 4200 and p["leverage"] == 3
    o = (await client.get("/v1/orders?limit=5")).json()["orders"][0]
    assert o["order_id"] == "FT-1124-0001" and o["state"] == "protected"
    assert (await client.get("/v1/orders?limit=0")).status_code == 422


async def test_nothing_the_trade_routes_say_names_the_price_source(world: World) -> None:
    client, h, _ = await signed_in(world)
    for name in dir(trade_copy):
        value = getattr(trade_copy, name)
        if name.isupper() and isinstance(value, str):
            assert not NAMING.search(value), name
    bodies = [
        (await client.get("/v1/instruments")).text,
        (await client.get("/v1/instruments/GOLD/stop-odds?stop_pct=1")).text,
        (
            await client.post(
                "/v1/cards",
                headers=h,
                json={
                    "symbol": "GOLD",
                    "side": "short",
                    "stop": "2010",
                    "risk_paise": 50000,
                    "leverage": 3,
                },
            )
        ).text,
        (await client.get("/v1/positions")).text,
    ]
    for body in bodies:
        assert not NAMING.search(json.dumps(json.loads(body)))


# --- margin mode --------------------------------------------------------------------


CARD = {"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000, "leverage": 5}


async def test_a_card_is_isolated_unless_the_request_says_cross(world: World) -> None:
    client, h, fake = await signed_in(world)
    b = (await client.post("/v1/cards", headers=h, json=CARD)).json()
    assert b["margin_mode"] == "isolated" and fake.modes == ["isolated"]
    b = (await client.post("/v1/cards", headers=h, json={**CARD, "margin_mode": "cross"})).json()
    assert b["margin_mode"] == "cross" and fake.modes == ["isolated", "cross"]


async def test_an_unknown_margin_mode_is_refused(world: World) -> None:
    client, h, _ = await signed_in(world)
    for bad in ("Cross", "portfolio", "", None, 1):
        r = await client.post("/v1/cards", headers=h, json={**CARD, "margin_mode": bad})
        assert r.status_code == 422, bad


async def test_the_stop_and_the_rupees_at_risk_are_the_same_in_both_modes(world: World) -> None:
    client, h, _ = await signed_in(world)
    iso = (await client.post("/v1/cards", headers=h, json=CARD)).json()
    crs = (await client.post("/v1/cards", headers=h, json={**CARD, "margin_mode": "cross"})).json()
    for key in ("stop", "contracts", "max_loss_paise", "requested_max_loss_paise", "margin_paise"):
        assert iso[key] == crs[key], key


async def test_a_card_describes_both_modes_in_rupees_for_the_toggle(world: World) -> None:
    client, h, _ = await signed_in(world)
    b = (await client.post("/v1/cards", headers=h, json=CARD)).json()
    iso, crs = b["margin_modes"]
    assert (iso["mode"], crs["mode"]) == ("isolated", "cross")
    assert iso["title"] == "Isolated" and crs["title"] == "Cross"
    assert iso["forced_close_can_cost_paise"] == b["margin_paise"]
    assert crs["forced_close_can_cost_paise"] >= iso["forced_close_can_cost_paise"]
    assert D(crs["forced_close_pct"]) >= D(iso["forced_close_pct"])
    assert b["same_in_both"] == trade_copy.SAME_IN_BOTH_MODES


async def test_the_cross_copy_says_the_honest_thing(world: World) -> None:
    client, h, _ = await signed_in(world)
    b = (await client.post("/v1/cards", headers=h, json=CARD)).json()
    iso, crs = b["margin_modes"]
    # What differs is the forced close, and the extra distance is not extra safety.
    assert "further" in crs["summary"]
    assert "account" in crs["summary"]
    assert "other trades" in crs["summary"]
    # The stop, rupees at risk and odds are the same either way, and it says so.
    assert "same" in b["same_in_both"] and "stop" in b["same_in_both"]
    assert "forced close" in iso["summary"]
    # No jargon a beginner has to look up.
    for word in ("collateral", "liquidation", "margin ratio", "maintenance"):
        assert word not in json.dumps(b["margin_modes"]).lower(), word


async def test_a_placed_order_says_which_mode_it_was_placed_in(world: World) -> None:
    client, h, _ = await signed_in(world)
    b = (await client.post("/v1/orders", headers=h, json={"card_id": str(uuid4())})).json()
    assert b["margin_mode"] == "isolated"


async def test_a_position_says_its_mode(world: World) -> None:
    client, _, _ = await signed_in(world)
    p = (await client.get("/v1/positions")).json()["positions"][0]
    assert p["margin_mode"] == "isolated"


# --- what the stops put at risk (Home "If every stop hit", Positions "from your stop") ------


def held(
    symbol: str,
    *,
    loss: int | None,
    distance: int | None = 4_000,
    mode: Literal["isolated", "cross"] = "isolated",
    contracts: int = 5,
) -> PositionView:
    return PositionView(
        symbol,
        symbol.title(),
        "long",
        contracts,
        D("2000.5"),
        D("2001"),
        1,
        4_200,
        0,
        D(3),
        1_000_000,
        D("1500"),
        D("1990"),
        None,
        True,
        NOW,
        margin_mode=mode,
        loss_at_stop_paise=loss,
        distance_to_stop_paise=distance,
    )


async def test_each_position_says_what_its_stop_costs_and_how_far_away_it_is(
    world: World,
) -> None:
    client, _, fake = await signed_in(world)
    fake.held = [held("GOLD", loss=50_000, distance=4_000)]
    body = (await client.get("/v1/positions")).json()
    (p,) = body["positions"]
    assert p["loss_at_stop_paise"] == 50_000 and p["distance_to_stop_paise"] == 4_000
    assert body["at_risk_if_all_stops_hit_paise"] == 50_000


async def test_the_account_figure_adds_every_stop_in_both_modes_and_a_partly_filled_one(
    world: World,
) -> None:
    client, _, fake = await signed_in(world)
    fake.held = [
        held("GOLD", loss=50_000),
        held("SILVER", loss=62_000, mode="cross"),
        held("OIL", loss=12_000, contracts=2),  # an entry that filled two of five
    ]
    body = (await client.get("/v1/positions")).json()
    assert body["at_risk_if_all_stops_hit_paise"] == 124_000


async def test_a_stop_that_locks_in_a_gain_never_shrinks_the_account_figure(
    world: World,
) -> None:
    client, _, fake = await signed_in(world)
    fake.held = [held("GOLD", loss=50_000), held("SILVER", loss=-30_000)]
    body = (await client.get("/v1/positions")).json()
    assert body["at_risk_if_all_stops_hit_paise"] == 50_000


async def test_one_unknown_stop_loss_makes_the_account_figure_unknown(world: World) -> None:
    client, _, fake = await signed_in(world)
    fake.held = [held("GOLD", loss=50_000), held("SILVER", loss=None, distance=None)]
    body = (await client.get("/v1/positions")).json()
    assert body["at_risk_if_all_stops_hit_paise"] is None
    assert body["positions"][1]["loss_at_stop_paise"] is None


async def test_nothing_open_means_nothing_at_risk(world: World) -> None:
    client, _, fake = await signed_in(world)
    fake.held = []
    body = (await client.get("/v1/positions")).json()
    assert body == {"positions": [], "at_risk_if_all_stops_hit_paise": 0}


async def test_the_margin_mode_copy_never_names_the_price_source(world: World) -> None:
    client, h, _ = await signed_in(world)
    b = (await client.post("/v1/cards", headers=h, json={**CARD, "margin_mode": "cross"})).text
    assert not NAMING.search(b)


# --- set-price entries, the ladder and the account ----------------------------------------


async def test_an_entry_the_trader_set_reaches_the_builder_and_comes_back_as_set(
    world: World,
) -> None:
    client, h, fake = await signed_in(world)
    r = await client.post("/v1/cards", headers=h, json={**CARD, "entry": "1995.5"})
    assert r.status_code == 200
    body = r.json()
    assert fake.entries == [D("1995.5")]
    assert body["entry"] == "1995.5"
    assert body["order_type"] == "limit" and body["rests"] is True
    assert "waits until the price comes to 1995.5" in body["entry_note"]


async def test_a_card_with_no_entry_is_built_at_the_live_price(world: World) -> None:
    client, h, fake = await signed_in(world)
    body = (await client.post("/v1/cards", headers=h, json=CARD)).json()
    assert fake.entries == [None]
    assert body["order_type"] == "market" and body["rests"] is False
    assert body["entry_note"] is None


async def test_a_limit_that_crosses_the_touch_says_it_fills_now(world: World) -> None:
    client, h, _ = await signed_in(world)
    body = (await client.post("/v1/cards", headers=h, json={**CARD, "entry": "2001"})).json()
    assert body["order_type"] == "limit" and body["rests"] is False
    assert "fills now" in body["entry_note"]


async def test_a_bad_entry_is_refused_before_the_builder_sees_it(world: World) -> None:
    client, h, fake = await signed_in(world)
    for bad in ("abc", "-5", "0", "1e3"):
        r = await client.post("/v1/cards", headers=h, json={**CARD, "entry": bad})
        assert r.status_code == 422, bad
    assert fake.entries == []


async def test_the_ladder_reads_and_saves_nothing(world: World) -> None:
    client, _, fake = await signed_in(world)
    r = await client.get(
        "/v1/leverage/context",
        params={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000},
    )
    assert r.status_code == 200
    body = r.json()
    assert [lv["level"] for lv in body["levels"]] == [1, 2, 3, 4, 5]
    assert [lv["allowed"] for lv in body["levels"]] == [True, True, True, False, False]
    assert [lv["is_default"] for lv in body["levels"]] == [True, False, False, False, False]
    assert body["blocked"] is None
    assert all(c[0] != "build_card" for c in fake.calls)  # no card was built, so none saved


async def test_a_ladder_with_no_allowed_level_says_why_in_one_sentence(world: World) -> None:
    client, _, fake = await signed_in(world)
    original = fake.leverage_context

    async def nothing_allowed(*a: Any, **k: Any) -> LeverageContext:
        got = await original(*a, **k)
        shut = tuple(
            LeverageLevelView(v.level, v.margin_paise, v.forced_close_pct, False, "no", False)
            for v in got.levels
        )
        return LeverageContext(got.symbol, got.side, got.margin_mode, got.contracts, shut)

    fake.leverage_context = nothing_allowed  # type: ignore[method-assign]
    body = (
        await client.get(
            "/v1/leverage/context",
            params={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000},
        )
    ).json()
    assert body["blocked"] == trade_copy.LEVERAGE_ALL_BLOCKED


async def test_a_ladder_blocked_by_the_trade_itself_says_the_true_cause(world: World) -> None:
    """User testing: Rs 5,000 on a Rs 500 limit said "Your stop is too far to keep a safe
    buffer" (stop 2.8% away, forced close 31% away). The cause was the per-trade limit."""
    client, _, fake = await signed_in(world)
    original = fake.leverage_context
    cause = "You asked to risk ₹5,000, above your ₹500 limit for one trade."

    async def oversized(*a: Any, **k: Any) -> LeverageContext:
        got = await original(*a, **k)
        shut = tuple(
            LeverageLevelView(v.level, v.margin_paise, v.forced_close_pct, False, "no", False)
            for v in got.levels
        )
        return LeverageContext(
            got.symbol, got.side, got.margin_mode, got.contracts, shut, blocked=cause
        )

    fake.leverage_context = oversized  # type: ignore[method-assign]
    body = (
        await client.get(
            "/v1/leverage/context",
            params={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 500000},
        )
    ).json()
    assert body["blocked"] == cause


async def test_the_account_route_carries_equity_and_locked_margin(world: World) -> None:
    client, _, _ = await signed_in(world)
    r = await client.get("/v1/account")
    assert r.status_code == 200
    body = r.json()
    assert body["equity_paise"] == 2_462_000
    assert body["locked_margin_paise"] == 300_000
    assert body["balance_paise"] + body["unrealised_paise"] == body["equity_paise"]
    assert all(isinstance(v, int) for k, v in body.items())  # integer paise, no float


async def test_the_new_copy_never_names_the_price_source(world: World) -> None:
    client, h, _ = await signed_in(world)
    bodies = [
        (await client.post("/v1/cards", headers=h, json={**CARD, "entry": "1995"})).text,
        (await client.post("/v1/cards", headers=h, json={**CARD, "entry": "2001"})).text,
        (await client.get("/v1/account")).text,
        (
            await client.get(
                "/v1/leverage/context",
                params={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000},
            )
        ).text,
    ]
    for body in bodies:
        assert not NAMING.search(body)


async def test_a_card_carries_its_prices_in_rupees_at_its_own_rate(world: World) -> None:
    """Rule 1: the prices a trader acts on are rupees, from the card's frozen rate."""
    client, h, _ = await signed_in(world)
    r = await client.post(
        "/v1/cards",
        headers=h,
        json={
            "symbol": "GOLD",
            "side": "long",
            "stop": "1990",
            "target": "2020",
            "risk_paise": 50000,
            "leverage": 3,
        },
    )
    assert r.status_code == 200, r.text
    b = r.json()
    # The fake builds at $2,000 with the test rate of 84 rupees to the dollar.
    assert b["entry"] == "2000" and b["entry_paise"] == 2000 * 84 * 100
    assert b["stop_paise"] == 1990 * 84 * 100
    assert b["target_paise"] == 2020 * 84 * 100
    for key in ("entry_paise", "stop_paise", "target_paise"):
        assert isinstance(b[key], int)


async def test_a_card_with_no_target_has_no_rupee_target(world: World) -> None:
    client, h, _ = await signed_in(world)
    r = await client.post(
        "/v1/cards",
        headers=h,
        json={"symbol": "GOLD", "side": "long", "stop": "1990", "risk_paise": 50000},
    )
    b = r.json()
    assert b["target"] is None and b["target_paise"] is None


async def test_an_instrument_carries_its_mark_in_rupees_when_known(world: World) -> None:
    client, _, _ = await signed_in(world)
    gold = (await client.get("/v1/instruments")).json()["instruments"][0]
    assert gold["mark"] == "2000.25" and gold["mark_paise"] == 16_802_100


# --- Option A: the stop from sign-up, leverage or capital -------------------------------


def _days(n: int, *, low: str, high: str) -> list[DailyBar]:
    return [DailyBar(NOW - timedelta(days=i + 1), D(100), D(high), D(low)) for i in range(n)]


ROOMY = AccountView(10_000_000, 10_000_000, 0, 10_000_000, 0, 10_000_000, 0)


async def test_sized_card_defaults_to_the_configured_capital_and_leverage(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.acct = ROOMY
    r = await client.post(
        "/v1/cards/sized", headers=headers, json={"symbol": "GOLD", "side": "long"}
    )
    assert r.status_code == 200, r.text
    b = r.json()
    # Assumption defaults: Rs 20,000 at 2x is a Rs 40,000 position; Rs 500 at risk
    # on it puts the stop 1.25% away, and the 2x target 2.5% away.
    assert (b["capital_paise"], b["leverage"], b["position_paise"]) == (2_000_000, 2, 4_000_000)
    assert b["card"]["leverage"] == 2
    assert b["card"]["stop"] == "1975"
    assert b["card"]["target"] == "2050"
    assert (b["stop_pct"], b["target_pct"], b["target_multiple"]) == ("1.2500", "2.5000", "2")
    # The engine sized it: never more than he accepts losing.
    assert b["card"]["max_loss_paise"] <= 50_000
    assert ("sized_card", ("GOLD", "long", 2_000_000, 2, D(2))) in fake.calls


async def test_sized_card_carries_the_leverage_he_chose(world: World) -> None:
    client, headers, _ = await signed_in(world)
    for level in (1, 3, 5):
        b = (
            await client.post(
                "/v1/cards/sized",
                headers=headers,
                json={"symbol": "GOLD", "side": "long", "leverage": level},
            )
        ).json()
        assert b["leverage"] == level and b["card"]["leverage"] == level
    # More leverage on the same capital: a bigger position, so a closer stop.
    one = (
        await client.post(
            "/v1/cards/sized",
            headers=headers,
            json={"symbol": "GOLD", "side": "long", "leverage": 1},
        )
    ).json()
    five = (
        await client.post(
            "/v1/cards/sized",
            headers=headers,
            json={"symbol": "GOLD", "side": "long", "leverage": 5},
        )
    ).json()
    assert D(five["stop_pct"]) < D(one["stop_pct"])


async def test_sized_card_refuses_leverage_above_five(world: World) -> None:
    client, headers, _ = await signed_in(world)
    r = await client.post(
        "/v1/cards/sized", headers=headers, json={"symbol": "GOLD", "side": "long", "leverage": 6}
    )
    assert r.status_code == 422


async def test_sized_card_takes_no_stop_or_rupee_loss_from_the_ticket(world: World) -> None:
    client, headers, _ = await signed_in(world)
    for extra in ({"stop": "1990"}, {"risk_paise": 1_000_000}):
        r = await client.post(
            "/v1/cards/sized", headers=headers, json={"symbol": "GOLD", "side": "long", **extra}
        )
        assert r.status_code == 422, extra


async def test_capital_is_never_above_his_free_money(world: World) -> None:
    client, headers, _ = await signed_in(world)
    # Rs 21,620 free, less the 20% of Rs 24,620 equity the margin check keeps
    # spare (Rs 4,924), is Rs 16,696: the slider tops out at Rs 15,000.
    b = (
        await client.post(
            "/v1/cards/sized",
            headers=headers,
            json={"symbol": "GOLD", "side": "long", "capital_paise": 5_000_000, "leverage": 2},
        )
    ).json()
    assert b["choices"]["capital_max_paise"] == 1_500_000
    assert b["choices"]["capital_min_paise"] == 1_000_000
    assert b["choices"]["capital_step_paise"] == 500_000
    assert b["choices"]["target_multiples"] == ["1.5", "2", "3"]
    assert b["capital_paise"] == 1_500_000


async def test_the_target_multiple_moves_the_target(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.acct = ROOMY
    b = (
        await client.post(
            "/v1/cards/sized",
            headers=headers,
            json={"symbol": "GOLD", "side": "short", "target_multiple": "3"},
        )
    ).json()
    assert b["card"]["stop"] == "2025" and b["card"]["target"] == "1925"
    r = await client.post(
        "/v1/cards/sized",
        headers=headers,
        json={"symbol": "GOLD", "side": "long", "target_multiple": "4"},
    )
    assert r.status_code == 422


async def test_stop_hit_and_target_reached_read_opposite_sides(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.acct = ROOMY
    # Every day fell 1.5% and rose 3%: a buy's 1.25% stop was hit every day and
    # its 2.5% target was reached every day; a sell's 1.25% stop too, but its
    # 2.5% target (a fall) never.
    fake.bars = _days(90, low="98.5", high="103")
    buy = (
        await client.post(
            "/v1/cards/sized", headers=headers, json={"symbol": "GOLD", "side": "long"}
        )
    ).json()
    assert (buy["stop_hit"]["count"], buy["target_reached"]["count"]) == (90, 90)
    sell = (
        await client.post(
            "/v1/cards/sized", headers=headers, json={"symbol": "GOLD", "side": "short"}
        )
    ).json()
    assert (sell["stop_hit"]["count"], sell["target_reached"]["count"]) == (90, 0)
    assert buy["stop_hit"]["status"] == "ok" and buy["stop_hit"]["message"] is None


async def test_not_enough_history_is_its_own_answer(world: World) -> None:
    client, headers, fake = await signed_in(world)
    fake.bars = _days(40, low="99", high="101")
    b = (
        await client.post(
            "/v1/cards/sized", headers=headers, json={"symbol": "GOLD", "side": "long"}
        )
    ).json()
    assert b["stop_hit"]["status"] == "not_enough_history"
    assert b["stop_hit"]["count"] is None and b["stop_hit"]["days_found"] == 40
    assert b["stop_hit"]["message"]
    assert not NAMING.search(json.dumps(b))


def test_sizing_choices_with_little_free_money() -> None:
    from fortitude_api.routes_trade import sizing_choices

    tight = sizing_choices(
        free_paise=730_000,
        equity_paise=1_000_000,
        min_paise=1_000_000,
        max_paise=5_000_000,
        step_paise=500_000,
        default_capital_paise=2_000_000,
        default_leverage=9,
    )
    # Rs 7,300 free less Rs 2,000 kept spare: the one Rs 5,000 step he can afford.
    assert (tight.capital_min_paise, tight.capital_max_paise) == (500_000, 500_000)
    assert tight.default_capital_paise == 500_000
    assert tight.default_leverage == 5
    none = sizing_choices(
        free_paise=0,
        equity_paise=0,
        min_paise=1_000_000,
        max_paise=5_000_000,
        step_paise=500_000,
        default_capital_paise=2_000_000,
        default_leverage=2,
    )
    assert none.capital_max_paise == 0
