"""The paper venue: matching, order types, flags, fees, margin, funding, gaps.

Covers spec acceptance tests for Paper venue 1, 2 and 3. The fee and funding
cases are hand-built rupee sums, written here before the venue existed.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.contracts import notional_usd
from fortitude_engine.paper import PaperVenue
from fortitude_engine.paper.behaviour import fidelity_report, unconfirmed_rules
from fortitude_engine.testing import FakeClock, FakeFeed, spec_for
from fortitude_engine.venues import BracketRequest, OrderRequest

D = Decimal
USER = uuid4()
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))


def make_venue(
    *,
    balance_paise: int = 2_500_000,
    spec: object = GOLD,
) -> tuple[PaperVenue, FakeFeed, FakeClock]:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    instrument = spec if isinstance(spec, type(GOLD)) else GOLD
    feed.set_book(
        instrument,
        bids=[("2000.00", 10), ("1999.50", 20)],
        asks=[("2000.50", 5), ("2001.00", 20)],
    )
    feed.set_mark(instrument, "2000.25")
    feed.funding_rates[instrument.instrument_id] = D("0.0001")
    venue = PaperVenue(
        user_id=USER,
        feed=feed,
        clock=clock,
        specs={instrument.instrument_id: instrument},
    )
    venue.open_account(Paise(balance_paise))
    return venue, feed, clock


def order(
    *,
    cid: str = "FT-1124-0001",
    side: str = "long",
    role: str = "entry",
    order_type: str = "market",
    size: int = 3,
    leverage: str = "3",
    limit: str | None = None,
    stop: str | None = None,
    tif: str = "gtc",
    post_only: bool = False,
    reduce_only: bool = False,
    spec: object = GOLD,
) -> OrderRequest:
    instrument = spec if isinstance(spec, type(GOLD)) else GOLD
    return OrderRequest(
        client_order_id=cid,
        user_id=USER,
        instrument_id=instrument.instrument_id,
        side=side,  # type: ignore[arg-type]
        role=role,  # type: ignore[arg-type]
        order_type=order_type,  # type: ignore[arg-type]
        size_contracts=size,
        leverage=D(leverage),
        limit_price=D(limit) if limit else None,
        stop_price=D(stop) if stop else None,
        time_in_force=tif,  # type: ignore[arg-type]
        post_only=post_only,
        reduce_only=reduce_only,
    )


# --- matching ---------------------------------------------------------------


async def test_a_market_buy_walks_the_asks_and_may_fill_at_several_prices() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(size=7))
    assert ack.accepted

    fills = await venue.fills_since(venue.clock.utc_now().replace(year=2000))
    assert [(f.price, f.size_contracts) for f in fills] == [
        (D("2000.50"), 5),
        (D("2001.00"), 2),
    ]
    assert all(f.liquidity == "taker" for f in fills)


async def test_no_fill_price_is_outside_the_walk_range_of_the_snapshot() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=7))
    fills = await venue.fills_since(venue.clock.utc_now().replace(year=2000))
    assert all(D("2000.50") <= f.price <= D("2001.00") for f in fills)


async def test_depth_exhausted_cancels_the_remainder() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(size=40))
    assert ack.accepted
    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None
    assert stored.filled_contracts == 25
    assert stored.state == "cancelled"
    assert stored.reason == "DEPTH_EXHAUSTED"


async def test_an_empty_side_rejects_no_liquidity() -> None:
    venue, feed, _ = make_venue()
    feed.set_book(GOLD, bids=[("2000.00", 10)], asks=[])
    ack = await venue.place_order(order())
    assert ack.reason == "NO_LIQUIDITY"


async def test_a_stale_book_rejects_a_marketable_order() -> None:
    venue, _, clock = make_venue()
    clock.advance(seconds=11)
    ack = await venue.place_order(order())
    assert ack.reason == "STALE_BOOK"


async def test_a_stale_book_never_blocks_an_exit() -> None:
    venue, _, clock = make_venue()
    await venue.place_order(order(cid="FT-1124-0001", size=3))
    clock.advance(seconds=11)
    ack = await venue.place_order(
        order(cid="FT-1124-0002-C", side="short", role="close", reduce_only=True)
    )
    assert ack.accepted, ack.reason


# --- order types and flags --------------------------------------------------


async def test_a_marketable_limit_takes_its_crossing_part_and_rests_the_rest() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(order_type="limit", limit="2000.50", size=8, tif="gtc"))
    assert ack.accepted
    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None
    assert stored.filled_contracts == 5
    assert stored.state == "partly_filled"


async def test_a_resting_limit_fills_only_when_the_opposite_best_crosses_it() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(order_type="limit", limit="1999.00", size=2))
    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None and stored.state == "resting"

    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("1998.00", 5)], asks=[("1998.50", 5)])
    feed.set_mark(GOLD, "1998.25")
    await venue.poll()

    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None
    assert stored.state == "filled"
    fills = await venue.fills_since(clock.utc_now().replace(year=2000))
    assert fills[0].price == D("1999.00")
    assert fills[0].liquidity == "maker"


async def test_ioc_fills_what_it_can_then_cancels() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(order_type="limit", limit="2000.50", size=8, tif="ioc"))
    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None
    assert stored.filled_contracts == 5
    assert stored.state == "cancelled"


async def test_fok_never_part_fills() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(order_type="limit", limit="2000.50", size=8, tif="fok"))
    assert ack.reason == "FOK_NOT_FILLABLE"
    assert await venue.fills_since(venue.clock.utc_now().replace(year=2000)) == []


async def test_fok_fills_in_full_when_the_depth_is_there() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(order_type="limit", limit="2001.00", size=8, tif="fok"))
    assert ack.accepted
    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None and stored.state == "filled"


async def test_post_only_is_rejected_when_it_would_cross() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(
        order(order_type="limit", limit="2000.50", size=2, post_only=True)
    )
    assert ack.reason == "POST_ONLY_WOULD_CROSS"


async def test_post_only_rests_as_maker_when_it_would_not_cross() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(
        order(order_type="limit", limit="1999.00", size=2, post_only=True)
    )
    assert ack.accepted
    stored = await venue.get_order_by_client_id("FT-1124-0001")
    assert stored is not None and stored.state == "resting"


async def test_reduce_only_with_no_position_is_rejected() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(
        order(cid="FT-1124-0009-C", side="short", role="close", reduce_only=True)
    )
    assert ack.reason == "REDUCE_ONLY_NO_POSITION"


async def test_reduce_only_is_clipped_to_the_open_position() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(cid="FT-1124-0001", size=3))
    await venue.place_order(
        order(cid="FT-1124-0002-C", side="short", role="close", size=10, reduce_only=True)
    )
    stored = await venue.get_order_by_client_id("FT-1124-0002-C")
    assert stored is not None
    assert stored.size_contracts == 3
    assert (await venue.positions()) == []


async def test_a_bad_tick_is_rejected() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(order_type="limit", limit="2000.51"))
    assert ack.reason == "BAD_TICK"


async def test_a_size_below_the_minimum_lot_is_rejected() -> None:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    chunky = spec_for("OIL", min_size_contracts=5, contract_value=D("0.01"))
    feed.set_book(chunky, bids=[("80.00", 50)], asks=[("80.05", 50)])
    feed.set_mark(chunky, "80.02")
    venue = PaperVenue(user_id=USER, feed=feed, clock=clock, specs={chunky.instrument_id: chunky})
    venue.open_account(Paise(2_500_000))

    small = OrderRequest(
        client_order_id="FT-1124-0001",
        user_id=USER,
        instrument_id=chunky.instrument_id,
        side="long",
        role="entry",
        order_type="market",
        size_contracts=3,
        leverage=D(3),
    )
    assert (await venue.place_order(small)).reason == "BELOW_MIN_SIZE"

    odd = OrderRequest(
        client_order_id="FT-1124-0002",
        user_id=USER,
        instrument_id=chunky.instrument_id,
        side="long",
        role="entry",
        order_type="market",
        size_contracts=7,
        leverage=D(3),
    )
    assert (await venue.place_order(odd)).reason == "BAD_SIZE"


async def test_leverage_above_five_is_rejected_by_the_venue_too() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_order(order(leverage="6"))
    assert ack.reason == "LEVERAGE_ABOVE_CAP"


async def test_a_duplicate_client_order_id_never_creates_a_second_order() -> None:
    venue, _, _ = make_venue()
    first = await venue.place_order(order(size=2))
    second = await venue.place_order(order(size=2))
    assert first.accepted
    assert second.accepted is False
    assert second.reason == "DUPLICATE_CLIENT_ORDER_ID"
    assert second.venue_order_id == first.venue_order_id
    assert len([o for o in venue.all_orders() if o.client_order_id == "FT-1124-0001"]) == 1


async def test_insufficient_margin_reserves_nothing() -> None:
    venue, _, _ = make_venue(balance_paise=1_000)
    ack = await venue.place_order(order(size=5))
    assert ack.reason == "INSUFFICIENT_MARGIN"
    wallet = await venue.wallet()
    assert wallet.locked_margin_paise == Paise(0)
    assert wallet.balance_paise == Paise(1_000)


async def test_a_missing_fx_figure_rejects_new_orders() -> None:
    venue, feed, _ = make_venue()
    feed.fx_rate = None
    assert (await venue.place_order(order())).reason == "NO_FX"


async def test_an_unknown_instrument_is_rejected() -> None:
    venue, _, _ = make_venue()
    stray = OrderRequest(
        client_order_id="FT-1124-0001",
        user_id=USER,
        instrument_id=uuid4(),
        side="long",
        role="entry",
        order_type="market",
        size_contracts=1,
        leverage=D(3),
    )
    assert (await venue.place_order(stray)).reason == "UNKNOWN_INSTRUMENT"


# --- stops ------------------------------------------------------------------


async def test_a_stop_on_the_wrong_side_of_mark_is_rejected() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=3))
    # A long's protective stop must sit below the mark, not above it.
    ack = await venue.place_order(
        order(
            cid="FT-1124-0001-S",
            side="short",
            role="stop",
            order_type="stop_market",
            stop="2100.00",
            reduce_only=True,
        )
    )
    assert ack.reason == "STOP_ON_WRONG_SIDE"


async def test_a_stop_triggers_on_mark_and_fills_into_the_book() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    ack = await venue.place_order(
        order(
            cid="FT-1124-0001-S",
            side="short",
            role="stop",
            order_type="stop_market",
            stop="1950.00",
            reduce_only=True,
        )
    )
    assert ack.accepted

    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("1949.00", 10)], asks=[("1949.50", 10)])
    feed.set_mark(GOLD, "1949.25")
    await venue.poll()

    stored = await venue.get_order_by_client_id("FT-1124-0001-S")
    assert stored is not None and stored.state == "filled"
    assert await venue.positions() == []


async def test_a_gap_fills_past_the_stop_and_the_loss_can_exceed_the_plan() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    await venue.place_order(
        order(
            cid="FT-1124-0001-S",
            side="short",
            role="stop",
            order_type="stop_market",
            stop="1990.00",
            reduce_only=True,
        )
    )
    clock.advance(hours=48)  # our servers were down over a weekend
    feed.set_book(GOLD, bids=[("1900.00", 10)], asks=[("1900.50", 10)])
    feed.set_mark(GOLD, "1900.25")
    await venue.poll()

    fills = [
        f
        for f in await venue.fills_since(clock.utc_now().replace(year=2000))
        if f.client_order_id == "FT-1124-0001-S"
    ]
    assert fills[0].price == D("1900.00")
    assert fills[0].price < D("1990.00")


async def test_a_stop_limit_rests_as_a_limit_after_it_triggers() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    await venue.place_order(
        order(
            cid="FT-1124-0001-S",
            side="short",
            role="stop",
            order_type="stop_limit",
            stop="1990.00",
            limit="1985.00",
            reduce_only=True,
        )
    )
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("1980.00", 10)], asks=[("1980.50", 10)])
    feed.set_mark(GOLD, "1980.25")
    await venue.poll()

    stored = await venue.get_order_by_client_id("FT-1124-0001-S")
    assert stored is not None
    # It triggered, and the book is below its limit, so it stays unfilled.
    assert stored.state == "resting"
    assert stored.filled_contracts == 0


# --- brackets ---------------------------------------------------------------


def bracket_for(venue: PaperVenue, *, size: int = 3) -> BracketRequest:
    return BracketRequest(
        entry=order(cid="FT-1124-0010", size=size, order_type="limit", limit="2000.50"),
        stop=order(
            cid="FT-1124-0010-S",
            side="short",
            role="stop",
            order_type="stop_market",
            stop="1950.00",
            size=size,
            reduce_only=True,
        ),
        target=order(
            cid="FT-1124-0010-T",
            side="short",
            role="target",
            order_type="limit",
            limit="2100.00",
            size=size,
            reduce_only=True,
        ),
    )


async def test_a_bracket_rests_its_stop_and_target_when_the_entry_fills() -> None:
    venue, _, _ = make_venue()
    ack = await venue.place_bracket(bracket_for(venue, size=3))
    assert ack.accepted

    stop = await venue.get_order_by_client_id("FT-1124-0010-S")
    target = await venue.get_order_by_client_id("FT-1124-0010-T")
    assert stop is not None and stop.state == "resting"
    assert target is not None and target.state == "resting"
    assert stop.size_contracts == 3


async def test_a_partial_entry_sizes_the_children_to_what_filled() -> None:
    venue, _, _ = make_venue()
    await venue.place_bracket(bracket_for(venue, size=8))
    stop = await venue.get_order_by_client_id("FT-1124-0010-S")
    assert stop is not None
    assert stop.size_contracts == 5  # the depth at 2000.50


async def test_a_bracket_whose_stop_cannot_be_placed_places_no_entry() -> None:
    venue, _, _ = make_venue()
    bad = BracketRequest(
        entry=order(cid="FT-1124-0011", size=3),
        # A long's stop above the mark is the wrong side.
        stop=order(
            cid="FT-1124-0011-S",
            side="short",
            role="stop",
            order_type="stop_market",
            stop="2500.00",
            size=3,
            reduce_only=True,
        ),
    )
    ack = await venue.place_bracket(bad)
    assert ack.accepted is False
    assert ack.reason == "STOP_ON_WRONG_SIDE"
    assert await venue.get_order_by_client_id("FT-1124-0011") is None
    assert await venue.positions() == []
    assert await venue.open_orders() == []


async def test_filling_the_target_cancels_the_stop() -> None:
    venue, feed, clock = make_venue()
    await venue.place_bracket(bracket_for(venue, size=3))
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("2100.50", 10)], asks=[("2101.00", 10)])
    feed.set_mark(GOLD, "2100.75")
    await venue.poll()

    target = await venue.get_order_by_client_id("FT-1124-0010-T")
    stop = await venue.get_order_by_client_id("FT-1124-0010-S")
    assert target is not None and target.state == "filled"
    assert stop is not None and stop.state == "cancelled"


async def test_the_stop_wins_when_both_would_fire_in_one_tick() -> None:
    venue, feed, clock = make_venue()
    await venue.place_bracket(bracket_for(venue, size=3))
    clock.advance(seconds=1)
    # A book wide enough to cross the target, with a mark below the stop.
    feed.set_book(GOLD, bids=[("2100.50", 10)], asks=[("2101.00", 10)])
    feed.set_mark(GOLD, "1940.00")
    await venue.poll()

    stop = await venue.get_order_by_client_id("FT-1124-0010-S")
    target = await venue.get_order_by_client_id("FT-1124-0010-T")
    assert stop is not None and stop.state == "filled"
    assert target is not None and target.state == "cancelled"


async def test_cancelling_an_entry_leaves_no_orphan_children() -> None:
    venue, _, _ = make_venue()
    await venue.place_bracket(
        BracketRequest(
            entry=order(cid="FT-1124-0012", size=2, order_type="limit", limit="1990.00"),
            stop=order(
                cid="FT-1124-0012-S",
                side="short",
                role="stop",
                order_type="stop_market",
                stop="1950.00",
                size=2,
                reduce_only=True,
            ),
            target=order(
                cid="FT-1124-0012-T",
                side="short",
                role="target",
                order_type="limit",
                limit="2100.00",
                size=2,
                reduce_only=True,
            ),
        )
    )
    cancel = await venue.cancel_order("FT-1124-0012")
    assert cancel.cancelled
    assert await venue.open_orders() == []


async def test_edit_bracket_resizes_the_children() -> None:
    venue, _, _ = make_venue()
    await venue.place_bracket(bracket_for(venue, size=3))
    from fortitude_engine.venues import EditBracketRequest

    ack = await venue.edit_bracket(
        EditBracketRequest(
            entry_client_order_id="FT-1124-0010",
            stop_size_contracts=2,
            target_size_contracts=2,
        )
    )
    assert ack.accepted
    stop = await venue.get_order_by_client_id("FT-1124-0010-S")
    assert stop is not None and stop.size_contracts == 2


async def test_cancel_of_an_unknown_order_says_so() -> None:
    venue, _, _ = make_venue()
    assert (await venue.cancel_order("nope")).reason == "NOT_FOUND"


async def test_cancel_of_a_filled_order_says_so() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=2))
    assert (await venue.cancel_order("FT-1124-0001")).reason == "ALREADY_TERMINAL"


# --- wallet, fees, margin ---------------------------------------------------


async def test_the_fee_and_gst_on_one_fill_match_a_hand_built_rupee_sum() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=2))
    fills = await venue.fills_since(venue.clock.utc_now().replace(year=2000))
    fill = fills[0]

    # notional = 2000.50 * 0.01 * 2 = $40.01
    # fee = 0.05% = $0.020005 -> 0.020005 * 84 = Rs 1.68042 -> 168 paise
    # gst = 18% of the fee = $0.0036009 -> Rs 0.30247 -> 30 paise
    assert notional_usd(price=D("2000.50"), contract_value=D("0.01"), contracts=2) == D("40.01")
    assert fill.fee_usd == D("0.020005")
    assert fill.fee_paise == Paise(168)
    assert fill.gst_paise == Paise(30)
    assert fill.fx_rate == D("84")


async def test_the_ledger_sum_is_the_reported_balance() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(cid="FT-1124-0001", size=2))
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("2010.00", 10)], asks=[("2010.50", 10)])
    feed.set_mark(GOLD, "2010.25")
    await venue.place_order(
        order(cid="FT-1124-0002-C", side="short", role="close", size=2, reduce_only=True)
    )
    wallet = await venue.wallet()
    assert wallet.balance_paise == venue.ledger_sum()


async def test_a_maker_fill_is_charged_the_maker_rate() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(order_type="limit", limit="1999.00", size=2))
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("1998.00", 5)], asks=[("1998.50", 5)])
    feed.set_mark(GOLD, "1998.25")
    await venue.poll()
    fill = (await venue.fills_since(clock.utc_now().replace(year=2000)))[0]
    assert fill.liquidity == "maker"
    assert fill.fee_usd == D("0.007996")  # 1999 * 0.01 * 2 * 0.0002


async def test_margin_is_locked_on_an_open_position_and_released_on_close() -> None:
    venue, _feed, clock = make_venue()
    await venue.place_order(order(cid="FT-1124-0001", size=3, leverage="5"))
    locked = (await venue.wallet()).locked_margin_paise
    # notional 2000.50 * 0.01 * 3 = $60.015; at 5x that is $12.003 = Rs 1008.25
    assert locked == Paise(100_825)

    clock.advance(seconds=1)
    await venue.place_order(
        order(cid="FT-1124-0002-C", side="short", role="close", size=3, reduce_only=True)
    )
    assert (await venue.wallet()).locked_margin_paise == Paise(0)


async def test_equity_is_balance_plus_unrealised_at_mark() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    clock.advance(seconds=1)
    feed.set_mark(GOLD, "2010.50")
    wallet = await venue.wallet()
    assert wallet.equity_paise > wallet.balance_paise


async def test_realised_profit_reaches_the_wallet() -> None:
    venue, feed, clock = make_venue()
    before = (await venue.wallet()).balance_paise
    await venue.place_order(order(cid="FT-1124-0001", size=3))
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("2100.00", 10)], asks=[("2100.50", 10)])
    feed.set_mark(GOLD, "2100.25")
    await venue.place_order(
        order(cid="FT-1124-0002-C", side="short", role="close", size=3, reduce_only=True)
    )
    after = (await venue.wallet()).balance_paise
    assert after > before


async def test_a_short_profits_when_the_price_falls() -> None:
    venue, feed, clock = make_venue()
    before = (await venue.wallet()).balance_paise
    await venue.place_order(order(cid="FT-1124-0001", side="short", size=3))
    clock.advance(seconds=1)
    feed.set_book(GOLD, bids=[("1900.00", 10)], asks=[("1900.50", 10)])
    feed.set_mark(GOLD, "1900.25")
    await venue.place_order(
        order(cid="FT-1124-0002-C", side="long", role="close", size=3, reduce_only=True)
    )
    assert (await venue.wallet()).balance_paise > before


# --- funding ----------------------------------------------------------------


async def test_funding_is_charged_at_the_interval_and_matches_a_hand_calculation() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3, leverage="3"))
    # Next 8-hour boundary after 09:30 UTC is 16:00 UTC.
    clock.advance(hours=7)
    feed.set_mark(GOLD, "2000.00", at=clock.utc_now())
    feed.set_book(
        GOLD,
        bids=[("1999.50", 10)],
        asks=[("2000.50", 10)],
        at=clock.utc_now(),
    )
    await venue.poll()

    charges = venue.funding_charges()
    assert len(charges) == 1
    # position value at mark: 2000 * 0.01 * 3 = $60; rate 0.0001 -> $0.006
    # -> Rs 0.504 -> 50 paise, paid by the long.
    assert charges[0].amount_paise == Paise(-50)


async def test_a_short_receives_funding_at_a_positive_rate() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(side="short", size=3))
    clock.advance(hours=7)
    feed.set_mark(GOLD, "2000.00", at=clock.utc_now())
    feed.set_book(GOLD, bids=[("1999.50", 10)], asks=[("2000.50", 10)], at=clock.utc_now())
    await venue.poll()
    assert venue.funding_charges()[0].amount_paise == Paise(50)


async def test_a_missing_funding_rate_is_skipped() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    del feed.funding_rates[GOLD.instrument_id]
    clock.advance(hours=7)
    feed.set_mark(GOLD, "2000.00", at=clock.utc_now())
    await venue.poll()
    assert venue.funding_charges() == []
    assert any(e.name == "funding.rate_missing" for e in venue.drain_events())


# --- liquidation ------------------------------------------------------------


async def test_a_position_is_force_closed_at_its_liquidation_price() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3, leverage="5"))
    position = (await venue.positions())[0]
    assert position.liquidation_price is not None

    clock.advance(seconds=1)
    feed.set_mark(GOLD, "1500.00", at=clock.utc_now())
    feed.set_book(GOLD, bids=[("1499.00", 50)], asks=[("1500.50", 50)], at=clock.utc_now())
    await venue.poll()

    assert await venue.positions() == []
    forced = [
        f
        for f in await venue.fills_since(clock.utc_now().replace(year=2000))
        if f.liquidity == "forced"
    ]
    assert len(forced) == 1
    assert forced[0].price == position.liquidation_price
    wallet = await venue.wallet()
    assert wallet.balance_paise >= Paise(0)


async def test_the_liquidation_price_is_within_one_tick_of_the_formula() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=3, leverage="5"))
    position = (await venue.positions())[0]
    from fortitude_engine.contracts import liquidation_price

    expected = liquidation_price(
        entry=position.avg_entry,
        leverage=D(5),
        maintenance_margin_fraction=GOLD.maintenance_margin_fraction,
        side="long",
    )
    assert position.liquidation_price is not None
    assert abs(position.liquidation_price - expected) <= GOLD.tick_size


# --- events and the fidelity report ----------------------------------------


async def test_every_venue_event_reaches_the_stream() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=2))
    await venue.place_order(order(cid="FT-1124-0002", leverage="9"))
    names = {event.name for event in venue.drain_events()}
    assert "venue.order_accepted" in names
    assert "venue.fill" in names
    assert "venue.order_rejected" in names


async def test_the_async_event_iterator_yields_what_was_queued() -> None:
    venue, _, _ = make_venue()
    await venue.place_order(order(size=2))
    seen = [event.name async for event in venue.events()]
    assert "venue.order_accepted" in seen


def test_the_fidelity_report_names_every_unconfirmed_rule() -> None:
    report = fidelity_report()
    assert "still to confirm" in report
    for rule in unconfirmed_rules():
        assert rule.name in report


async def test_the_venue_satisfies_the_venue_protocol() -> None:
    from fortitude_engine.venues import OrderVenue

    venue, _, _ = make_venue()
    assert isinstance(venue, OrderVenue)
    assert PaperVenue.venue == "paper"


async def test_open_account_refuses_a_negative_balance() -> None:
    clock = FakeClock()
    feed = FakeFeed(clock=clock)
    venue = PaperVenue(user_id=USER, feed=feed, clock=clock, specs={})
    with pytest.raises(ValueError, match="balance"):
        venue.open_account(Paise(-1))


# --- margin mode: where the forced close sits -------------------------------


async def _short_30_at_5x(mode: str) -> tuple[PaperVenue, FakeFeed, FakeClock]:
    venue, feed, clock = make_venue(balance_paise=10_000_000)
    feed.set_book(
        GOLD,
        bids=[("2000.00", 50), ("1999.50", 50)],
        asks=[("2000.50", 50), ("2001.00", 50)],
    )
    request = order(side="short", size=30, leverage="5")
    ack = await venue.place_order(replace(request, margin_mode=mode))  # type: ignore[arg-type]
    assert ack.accepted
    return venue, feed, clock


async def _move_mark(feed: FakeFeed, clock: FakeClock, price: str) -> None:
    clock.advance(seconds=1)
    feed.set_mark(GOLD, price, at=clock.utc_now())
    feed.set_book(
        GOLD,
        bids=[(str(D(price) - D("0.5")), 500)],
        asks=[(str(D(price) + D("0.5")), 500)],
        at=clock.utc_now(),
    )


async def test_an_order_is_isolated_unless_it_says_cross() -> None:
    assert order().margin_mode == "isolated"
    venue, _, _ = make_venue()
    await venue.place_order(order(size=2))
    assert (await venue.positions())[0].margin_mode == "isolated"


async def test_a_cross_position_reports_its_mode_and_a_further_forced_close() -> None:
    iso, _, _ = await _short_30_at_5x("isolated")
    crs, _, _ = await _short_30_at_5x("cross")
    iso_pos = (await iso.positions())[0]
    crs_pos = (await crs.positions())[0]
    assert crs_pos.margin_mode == "cross"
    assert iso_pos.liquidation_price is not None and crs_pos.liquidation_price is not None
    assert crs_pos.liquidation_price > iso_pos.liquidation_price
    # Same size, same entry, same margin locked: only the forced close differs.
    assert crs_pos.margin_paise == iso_pos.margin_paise
    assert crs_pos.size_contracts == iso_pos.size_contracts


async def test_the_isolated_forced_close_is_the_same_as_before_margin_modes() -> None:
    from fortitude_engine.contracts import liquidation_price

    venue, _, _ = await _short_30_at_5x("isolated")
    position = (await venue.positions())[0]
    expected = liquidation_price(
        entry=position.avg_entry,
        leverage=D(5),
        maintenance_margin_fraction=GOLD.maintenance_margin_fraction,
        side="short",
    )
    assert position.liquidation_price is not None
    assert abs(position.liquidation_price - expected) <= GOLD.tick_size


async def test_a_price_that_force_closes_an_isolated_trade_leaves_a_cross_trade_open() -> None:
    iso, iso_feed, iso_clock = await _short_30_at_5x("isolated")
    crs, crs_feed, crs_clock = await _short_30_at_5x("cross")
    await _move_mark(iso_feed, iso_clock, "2500.00")
    await _move_mark(crs_feed, crs_clock, "2500.00")
    await iso.poll()
    await crs.poll()
    assert await iso.positions() == []
    assert len(await crs.positions()) == 1


async def test_a_cross_forced_close_costs_the_account_not_just_the_trade() -> None:
    venue, feed, clock = await _short_30_at_5x("cross")
    position = (await venue.positions())[0]
    start = (await venue.wallet()).balance_paise
    await _move_mark(feed, clock, "6000.00")
    await venue.poll()
    assert await venue.positions() == []
    lost = int(start) - int((await venue.wallet()).balance_paise)
    # Far more than the trade's own margin ...
    assert lost > int(position.margin_paise) * 3
    # ... and never into the walled-off 20% reserve.
    assert int((await venue.wallet()).balance_paise) >= 10_000_000 * 20 // 100


async def test_other_trades_margin_is_not_borrowed_by_a_cross_position() -> None:
    alone, _, _ = await _short_30_at_5x("cross")
    alone_liq = (await alone.positions())[0].liquidation_price

    venue, feed, _ = make_venue(balance_paise=10_000_000)
    silver = spec_for("SILVER", contract_value=D("0.1"), tick_size=D("0.01"))
    venue._specs[silver.instrument_id] = silver
    feed.set_book(
        GOLD,
        bids=[("2000.00", 50), ("1999.50", 50)],
        asks=[("2000.50", 50), ("2001.00", 50)],
    )
    feed.set_book(silver, bids=[("30.00", 5000)], asks=[("30.05", 5000)])
    feed.set_mark(silver, "30.02")
    await venue.place_order(
        order(cid="FT-1124-0009", side="short", size=1000, leverage="5", spec=silver)
    )
    gold = replace(order(side="short", size=30, leverage="5"), margin_mode="cross")
    await venue.place_order(gold)
    busy_liq = next(p for p in await venue.positions() if p.instrument_id == GOLD.instrument_id)
    assert alone_liq is not None and busy_liq.liquidation_price is not None
    assert busy_liq.liquidation_price < alone_liq


# --- review R5: exits never walk an old book, and are never refused ---------


async def _long_with_stop(stop: str = "1950.00") -> tuple[PaperVenue, FakeFeed, object]:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    ack = await venue.place_order(
        order(
            cid="FT-1124-0001-S",
            side="short",
            role="stop",
            order_type="stop_market",
            stop=stop,
            reduce_only=True,
        )
    )
    assert ack.accepted
    return venue, feed, clock


async def test_a_stop_on_an_old_book_fills_at_the_mark_less_slippage() -> None:
    from fortitude_engine.paper.behaviour import (
        EXIT_BOOK_MAX_AGE_SECONDS,
        EXIT_FALLBACK_SLIPPAGE_BPS,
    )

    venue, feed, clock = await _long_with_stop()
    # The last book anyone saw still shows bids at 2000: depth long gone.
    stale_at = clock.utc_now()  # type: ignore[attr-defined]
    feed.set_book(GOLD, bids=[("2000.00", 10)], asks=[("2000.50", 10)], at=stale_at)
    clock.advance(seconds=EXIT_BOOK_MAX_AGE_SECONDS + 1)  # type: ignore[attr-defined]
    feed.set_mark(GOLD, "1940.00")
    await venue.poll()

    stored = await venue.get_order_by_client_id("FT-1124-0001-S")
    assert stored is not None and stored.state == "filled"
    assert await venue.positions() == []
    fills = [
        f
        for f in await venue.fills_since(stale_at.replace(year=2000))
        if f.client_order_id == "FT-1124-0001-S"
    ]
    # 1940 less 0.5% is 1930.30, already on gold's 0.05 tick.
    expected = D("1940.00") * (1 - D(EXIT_FALLBACK_SLIPPAGE_BPS) / D(10_000))
    assert expected == D("1930.30")
    assert sum(f.size_contracts for f in fills) == 3
    assert all(f.price == expected for f in fills)
    # Never the old 2000 bid: a missing book never prices an exit better.
    assert all(f.price < D("1940.00") for f in fills)


async def test_a_stop_with_no_book_at_all_still_closes() -> None:
    venue, feed, clock = await _long_with_stop()
    feed.books.pop(GOLD.instrument_id)
    clock.advance(seconds=1)  # type: ignore[attr-defined]
    feed.set_mark(GOLD, "1945.00")
    await venue.poll()

    stored = await venue.get_order_by_client_id("FT-1124-0001-S")
    assert stored is not None and stored.state == "filled"
    assert await venue.positions() == []


async def test_a_stop_on_a_fresh_book_still_walks_the_book() -> None:
    venue, feed, clock = await _long_with_stop()
    clock.advance(seconds=1)  # type: ignore[attr-defined]
    feed.set_book(GOLD, bids=[("1949.00", 10)], asks=[("1949.50", 10)])
    feed.set_mark(GOLD, "1935.00")  # the mark is not what a fresh book fills at
    await venue.poll()
    fills = [
        f
        for f in await venue.fills_since(clock.utc_now().replace(year=2000))  # type: ignore[attr-defined]
        if f.client_order_id == "FT-1124-0001-S"
    ]
    assert fills and all(f.price == D("1949.00") for f in fills)


async def test_a_target_does_not_cross_on_an_old_book() -> None:
    from fortitude_engine.paper.behaviour import EXIT_BOOK_MAX_AGE_SECONDS

    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    await venue.place_order(
        order(
            cid="FT-1124-0001-T",
            side="short",
            role="target",
            order_type="limit",
            limit="2100.00",
            reduce_only=True,
        )
    )
    # A book that once crossed the target, now too old to believe.
    feed.set_book(GOLD, bids=[("2100.50", 10)], asks=[("2101.00", 10)])
    clock.advance(seconds=EXIT_BOOK_MAX_AGE_SECONDS + 1)
    feed.set_mark(GOLD, "2050.00")
    await venue.poll()
    stored = await venue.get_order_by_client_id("FT-1124-0001-T")
    assert stored is not None and stored.state == "resting"

    # A fresh book that crosses fills it.
    feed.set_book(GOLD, bids=[("2100.50", 10)], asks=[("2101.00", 10)])
    await venue.poll()
    stored = await venue.get_order_by_client_id("FT-1124-0001-T")
    assert stored is not None and stored.state == "filled"


async def test_a_market_close_on_an_old_book_is_never_refused() -> None:
    from fortitude_engine.paper.behaviour import EXIT_BOOK_MAX_AGE_SECONDS

    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    clock.advance(seconds=EXIT_BOOK_MAX_AGE_SECONDS + 5)
    feed.set_mark(GOLD, "2010.00")
    ack = await venue.place_order(
        order(cid="FT-1124-0002", side="short", role="close", size=3, reduce_only=True)
    )
    assert ack.accepted
    assert await venue.positions() == []


# --- review R6b: funding is charged at the rate of the window that settled ---


async def test_funding_uses_the_window_that_just_ended_not_the_next_ones_prediction() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3, leverage="3"))
    day = clock.utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
    # The window 08:00-16:00 ran at 0.0001. By the time the charge for 16:00 is
    # worked out, ingest has already stored the *next* window's prediction.
    feed.funding_history[GOLD.instrument_id] = [
        (day.replace(hour=8), D("0.0001")),
        (day.replace(hour=16), D("0.0009")),
    ]
    feed.funding_rates[GOLD.instrument_id] = D("0.0009")  # the latest row
    clock.advance(hours=7)
    feed.set_mark(GOLD, "2000.00", at=clock.utc_now())
    feed.set_book(GOLD, bids=[("1999.50", 10)], asks=[("2000.50", 10)], at=clock.utc_now())
    await venue.poll()

    charges = venue.funding_charges()
    assert len(charges) == 1
    assert charges[0].rate == D("0.0001")
    assert charges[0].amount_paise == Paise(-50)  # the same hand sum as above


async def test_a_market_close_with_no_book_fills_at_the_mark_less_slippage() -> None:
    """Rule 11: a close is never refused, not even with no book at all."""
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    feed.books.pop(GOLD.instrument_id)
    feed.set_mark(GOLD, "2010.00")
    ack = await venue.place_order(
        order(cid="FT-1124-0002", side="short", role="close", size=3, reduce_only=True)
    )
    assert ack.accepted, ack.reason
    assert await venue.positions() == []
    fills = [
        f
        for f in await venue.fills_since(clock.utc_now().replace(year=2000))
        if f.client_order_id == "FT-1124-0002"
    ]
    assert fills and all(f.price == D("1999.95") for f in fills)  # 2010 less 0.5%


async def test_a_market_close_against_an_empty_side_fills_at_the_mark_less_slippage() -> None:
    venue, feed, clock = make_venue()
    await venue.place_order(order(size=3))
    feed.set_book(GOLD, bids=[], asks=[("2000.50", 10)])
    feed.set_mark(GOLD, "2010.00")
    ack = await venue.place_order(
        order(cid="FT-1124-0002", side="short", role="close", size=3, reduce_only=True)
    )
    assert ack.accepted, ack.reason
    assert await venue.positions() == []
    fills = [
        f
        for f in await venue.fills_since(clock.utc_now().replace(year=2000))
        if f.client_order_id == "FT-1124-0002"
    ]
    assert fills and all(f.price == D("1999.95") for f in fills)


async def test_a_reduce_only_market_order_with_no_book_is_not_refused() -> None:
    venue, feed, _clock = make_venue()
    await venue.place_order(order(size=3))
    feed.books.pop(GOLD.instrument_id)
    ack = await venue.place_order(
        order(cid="FT-1124-0003", side="short", role="entry", size=3, reduce_only=True)
    )
    assert ack.accepted, ack.reason
    assert await venue.positions() == []
