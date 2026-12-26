"""PRD test 7: paper fidelity, against separately written oracles.

The oracles in this file — the book walk, the fee and GST sum, the funding sum —
are written here by hand, from the spec, not imported from the venue. That is
the point: if both sides were the same code the test would prove only that the
code agrees with itself.

The bar is the one the spec settles on (Paper venue 4, Discuss 1): there is no
venue account, so "matches Delta" means "matches Delta's documented rules and
the recorded data". The fidelity report says so and lists every rule still to
confirm.
"""

from __future__ import annotations

import random
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.paper import PaperVenue, fidelity_report, unconfirmed_rules
from fortitude_engine.paper.replay import PackEvent, Scenario, ScenarioStep, replay
from fortitude_engine.testing import START, TEST_USER, FakeClock, FakeFeed, spec_for
from fortitude_engine.venues import OrderRequest

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))


# --- the oracles ------------------------------------------------------------


def oracle_walk(levels: list[tuple[str, int]], size: int) -> list[tuple[Decimal, int]]:
    out: list[tuple[Decimal, int]] = []
    left = size
    for price, available in levels:
        if left <= 0:
            break
        take = min(left, available)
        out.append((Decimal(price), take))
        left -= take
    return out


def oracle_fee_paise(
    fills: list[tuple[Decimal, int]], *, rate: Decimal, fx: Decimal
) -> tuple[int, int]:
    """Fee and GST in paise, computed the long way round."""
    fee_total = 0
    gst_total = 0
    for price, size in fills:
        notional = price * D("0.01") * Decimal(size)
        fee = notional * rate
        gst = fee * D("0.18")
        fee_total += int((fee * fx * 100).quantize(D(1), rounding=ROUND_HALF_UP))
        gst_total += int((gst * fx * 100).quantize(D(1), rounding=ROUND_HALF_UP))
    return fee_total, gst_total


# --- packs ------------------------------------------------------------------


def calm_pack(*, minutes: int = 5) -> list[PackEvent]:
    """A quiet hour, one book update a minute."""
    out: list[PackEvent] = []
    for minute in range(minutes):
        at = START + timedelta(minutes=minute)
        out.append(
            PackEvent(
                at=at,
                kind="book",
                instrument_id=GOLD.instrument_id,
                body={
                    "bids": [["2000.00", 10], ["1999.50", 20]],
                    "asks": [["2000.50", 5], ["2001.00", 20]],
                },
            )
        )
        out.append(
            PackEvent(
                at=at,
                kind="mark",
                instrument_id=GOLD.instrument_id,
                body={"mark": "2000.25"},
            )
        )
        out.append(
            PackEvent(
                at=at,
                kind="funding",
                instrument_id=GOLD.instrument_id,
                body={"rate": "0.0001"},
            )
        )
    out.append(PackEvent(at=START, kind="fx", instrument_id=None, body={"usd_inr": "84"}))
    return out


def gap_pack() -> list[PackEvent]:
    """A weekend: the book reopens far below where it closed."""
    out = calm_pack(minutes=2)
    reopen = START + timedelta(hours=48)
    out.append(
        PackEvent(
            at=reopen,
            kind="book",
            instrument_id=GOLD.instrument_id,
            body={"bids": [["1900.00", 50]], "asks": [["1900.50", 50]]},
        )
    )
    out.append(
        PackEvent(
            at=reopen,
            kind="mark",
            instrument_id=GOLD.instrument_id,
            body={"mark": "1900.25"},
        )
    )
    return out


def market_buy(cid: str, size: int, at_minute: int = 1) -> ScenarioStep:
    return ScenarioStep(
        at=START + timedelta(minutes=at_minute),
        request=OrderRequest(
            client_order_id=cid,
            user_id=TEST_USER,
            instrument_id=GOLD.instrument_id,
            side="long",
            role="entry",
            order_type="market",
            size_contracts=size,
            leverage=D(3),
        ),
    )


# --- determinism ------------------------------------------------------------


async def test_the_same_pack_and_scenario_give_identical_output() -> None:
    scenario = Scenario(
        opening_balance_paise=Paise(2_500_000), steps=[market_buy("FT-1124-0001", 6)]
    )
    specs = {GOLD.instrument_id: GOLD}
    first = await replay(pack=calm_pack(), scenario=scenario, specs=specs, user_id=TEST_USER)
    second = await replay(pack=calm_pack(), scenario=scenario, specs=specs, user_id=TEST_USER)
    assert first.digest() == second.digest()


async def test_an_empty_pack_is_refused_rather_than_silently_passing() -> None:
    with pytest.raises(ValueError, match="empty pack"):
        await replay(
            pack=[],
            scenario=Scenario(opening_balance_paise=Paise(1)),
            specs={GOLD.instrument_id: GOLD},
            user_id=TEST_USER,
        )


# --- fills versus the oracle -----------------------------------------------


async def test_a_market_buy_equals_the_independent_book_walk_exactly() -> None:
    asks = [("2000.50", 5), ("2001.00", 20)]
    for size in (1, 3, 5, 6, 12, 25):
        result = await replay(
            pack=calm_pack(),
            scenario=Scenario(
                opening_balance_paise=Paise(50_000_000),
                steps=[market_buy(f"FT-1124-{size:04d}", size)],
            ),
            specs={GOLD.instrument_id: GOLD},
            user_id=TEST_USER,
        )
        assert [(fill.price, fill.size_contracts) for fill in result.fills] == oracle_walk(
            asks, size
        ), size


async def test_no_fill_price_is_outside_the_bid_to_ask_walk_range() -> None:
    result = await replay(
        pack=calm_pack(),
        scenario=Scenario(
            opening_balance_paise=Paise(50_000_000),
            steps=[market_buy("FT-1124-0001", 12)],
        ),
        specs={GOLD.instrument_id: GOLD},
        user_id=TEST_USER,
    )
    assert result.fills
    assert all(D("2000.50") <= fill.price <= D("2001.00") for fill in result.fills)


async def test_the_fee_and_gst_match_the_hand_built_rupee_sum_to_the_paise() -> None:
    size = 6
    result = await replay(
        pack=calm_pack(),
        scenario=Scenario(
            opening_balance_paise=Paise(50_000_000),
            steps=[market_buy("FT-1124-0001", size)],
        ),
        specs={GOLD.instrument_id: GOLD},
        user_id=TEST_USER,
    )
    walked = oracle_walk([("2000.50", 5), ("2001.00", 20)], size)
    fee, gst = oracle_fee_paise(walked, rate=GOLD.taker_fee_rate, fx=D("84"))
    assert sum(int(fill.fee_paise) for fill in result.fills) == fee
    assert sum(int(fill.gst_paise) for fill in result.fills) == gst


async def test_changing_a_fee_rate_fails_the_fee_test() -> None:
    """Spec acceptance test 3: the fee check has to be able to fail."""
    size = 6
    dearer = spec_for(
        "GOLD",
        contract_value=D("0.01"),
        tick_size=D("0.05"),
        taker_fee_rate=D("0.002"),
        instrument_id=GOLD.instrument_id,
    )
    result = await replay(
        pack=calm_pack(),
        scenario=Scenario(
            opening_balance_paise=Paise(50_000_000),
            steps=[market_buy("FT-1124-0001", size)],
        ),
        specs={GOLD.instrument_id: dearer},
        user_id=TEST_USER,
    )
    walked = oracle_walk([("2000.50", 5), ("2001.00", 20)], size)
    at_the_old_rate, _ = oracle_fee_paise(walked, rate=GOLD.taker_fee_rate, fx=D("84"))
    assert sum(int(fill.fee_paise) for fill in result.fills) != at_the_old_rate


# --- funding versus the oracle ---------------------------------------------


async def test_funding_over_a_replay_matches_an_independent_calculation() -> None:
    # Three days of calm, so nine 8-hour settlements on the UTC grid.
    pack = []
    for hour in range(0, 73, 1):
        at = START + timedelta(hours=hour)
        pack.append(
            PackEvent(
                at=at,
                kind="book",
                instrument_id=GOLD.instrument_id,
                body={
                    "bids": [["2000.00", 50]],
                    "asks": [["2000.50", 50]],
                },
            )
        )
        pack.append(
            PackEvent(
                at=at,
                kind="mark",
                instrument_id=GOLD.instrument_id,
                body={"mark": "2000.00"},
            )
        )
        pack.append(
            PackEvent(
                at=at,
                kind="funding",
                instrument_id=GOLD.instrument_id,
                body={"rate": "0.0001"},
            )
        )
    pack.append(PackEvent(at=START, kind="fx", instrument_id=None, body={"usd_inr": "84"}))

    result = await replay(
        pack=pack,
        scenario=Scenario(
            opening_balance_paise=Paise(50_000_000),
            steps=[market_buy("FT-1124-0001", 3, at_minute=0)],
        ),
        specs={GOLD.instrument_id: GOLD},
        user_id=TEST_USER,
    )

    # The oracle: 2000 * 0.01 * 3 = $60 of value, 0.01% a settlement, 84/USD.
    per_settlement = int((D(60) * D("0.0001") * D("84") * 100).quantize(D(1)))
    charges = len(
        [boundary for boundary in range(0, 73, 8) if START + timedelta(hours=boundary) > START]
    )
    assert charges == 9
    assert int(result.funding_paise) == -per_settlement * charges


# --- the gap ---------------------------------------------------------------


async def test_a_stop_in_a_gap_fills_at_the_book_not_at_the_stop() -> None:
    """Spec acceptance test 2: stop at 100, book opens at 97, fill at 97."""
    steps = [
        market_buy("FT-1124-0001", 3, at_minute=0),
        ScenarioStep(
            at=START + timedelta(minutes=1),
            request=OrderRequest(
                client_order_id="FT-1124-0001-S",
                user_id=TEST_USER,
                instrument_id=GOLD.instrument_id,
                side="short",
                role="stop",
                order_type="stop_market",
                size_contracts=3,
                leverage=D(3),
                stop_price=D("1990.00"),
                reduce_only=True,
            ),
        ),
    ]
    result = await replay(
        pack=gap_pack(),
        scenario=Scenario(opening_balance_paise=Paise(50_000_000), steps=steps),
        specs={GOLD.instrument_id: GOLD},
        user_id=TEST_USER,
    )
    stop_fills = [fill for fill in result.fills if fill.client_order_id == "FT-1124-0001-S"]
    assert stop_fills
    assert stop_fills[0].price == D("1900.00")
    assert stop_fills[0].price < D("1990.00")


# --- the ledger property ---------------------------------------------------


async def test_the_ledger_sum_is_the_balance_after_a_thousand_random_orders() -> None:
    """Spec, Paper venue 2, acceptance test 2."""
    rng = random.Random(20261124)
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    venue = PaperVenue(user_id=TEST_USER, feed=feed, clock=clock, specs={GOLD.instrument_id: GOLD})
    venue.open_account(Paise(500_000_000))
    feed.funding_rates[GOLD.instrument_id] = D("0.0001")

    price = D("2000.00")
    for index in range(1000):
        clock.advance(seconds=5)
        price = price + D(rng.randint(-50, 50)) / D(10)
        bid = price.quantize(D("0.05"))
        feed.set_book(
            GOLD,
            bids=[(str(bid), rng.randint(1, 40))],
            asks=[(str(bid + D("0.50")), rng.randint(1, 40))],
            at=clock.utc_now(),
        )
        feed.set_mark(GOLD, str(bid + D("0.25")), at=clock.utc_now())

        side = "long" if rng.random() < 0.5 else "short"
        await venue.place_order(
            OrderRequest(
                client_order_id=f"FT-1124-{index:04d}",
                user_id=TEST_USER,
                instrument_id=GOLD.instrument_id,
                side=side,  # type: ignore[arg-type]
                role="entry",
                order_type="market",
                size_contracts=rng.randint(1, 5),
                leverage=D(rng.randint(1, 5)),
            )
        )
        await venue.poll()

        wallet = await venue.wallet()
        assert wallet.balance_paise == venue.ledger_sum(), index
        assert int(wallet.balance_paise) >= 0, index


# --- the readout -----------------------------------------------------------


def test_the_fidelity_report_states_the_bar_and_lists_what_is_unconfirmed() -> None:
    report = fidelity_report()
    assert "no venue account" in report
    assert "documented rules" in report
    unconfirmed = unconfirmed_rules()
    assert unconfirmed, "a report with nothing to confirm would be the suspicious one"
    for rule in unconfirmed:
        assert rule.name in report
        assert rule.source in report


def test_every_unconfirmed_rule_names_where_it_came_from() -> None:
    for rule in unconfirmed_rules():
        assert rule.source.strip()
        assert rule.value.strip()


async def test_a_replay_never_asks_the_wall_clock() -> None:
    """Determinism is only true if nothing reaches for `datetime.now()`."""
    result = await replay(
        pack=calm_pack(),
        scenario=Scenario(
            opening_balance_paise=Paise(2_500_000),
            steps=[market_buy("FT-1124-0001", 2)],
        ),
        specs={GOLD.instrument_id: GOLD},
        user_id=TEST_USER,
    )
    # Every fill is stamped inside the pack's own window, plus the 100 ms the
    # venue models as latency.
    for fill in result.fills:
        assert START <= fill.ts <= START + timedelta(minutes=10)


async def test_a_pack_loads_from_ndjson_on_disk(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import json
    from pathlib import Path

    from fortitude_engine.paper.replay import load_pack

    path = Path(tmp_path) / "pack.ndjson"
    rows = [
        {
            "at": START.isoformat(),
            "kind": "book",
            "symbol": "GOLD",
            "body": {"bids": [["2000.00", 5]], "asks": [["2000.50", 5]]},
        },
        {
            "at": START.isoformat(),
            "kind": "mark",
            "symbol": "GOLD",
            "body": {"mark": "2000.25"},
        },
        {"at": START.isoformat(), "kind": "fx", "body": {"usd_inr": "84"}},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n\n", encoding="utf-8")

    loaded = list(load_pack(path, instruments={"GOLD": GOLD.instrument_id}))
    assert len(loaded) == 3
    assert loaded[0].kind == "book"
    assert loaded[0].instrument_id == GOLD.instrument_id
    assert loaded[2].instrument_id is None


async def test_a_scenario_records_its_rejections() -> None:
    result = await replay(
        pack=calm_pack(),
        scenario=Scenario(
            opening_balance_paise=Paise(2_500_000),
            steps=[
                ScenarioStep(
                    at=START + timedelta(minutes=1),
                    request=OrderRequest(
                        client_order_id="FT-1124-0099",
                        user_id=TEST_USER,
                        instrument_id=uuid4(),
                        side="long",
                        role="entry",
                        order_type="market",
                        size_contracts=1,
                        leverage=D(3),
                    ),
                )
            ],
        ),
        specs={GOLD.instrument_id: GOLD},
        user_id=TEST_USER,
    )
    assert result.rejections == [("FT-1124-0099", "UNKNOWN_INSTRUMENT")]
