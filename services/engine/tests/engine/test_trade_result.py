"""What a closed trade actually cost, which is what Module 6 reads.

RECONCILE item 6c. ``positions.exit_price``, ``fees_paise``, ``gst_paise``,
``funding_paise`` and ``exit_reason`` exist (0023) and nothing wrote them, so the
daily summary and the trades CSV showed gross. ``net = realised - fees - gst -
funding`` and all three cost columns are CHECKed positive, so the signs here are
load-bearing: a fee stored negative would read as income.

Pure, like the rest of the money path: a fill in, a tally out, no database and
no venue. The ``db``-marked half is ``tests/pg/test_positions_pg.py``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.orders.result import TradeResult, exit_reason_for, net_result_paise
from fortitude_engine.testing import START, TEST_USER, spec_for
from fortitude_engine.venues import VenueFill

D = Decimal
GOLD = spec_for("XAUTUSD", contract_value=D("0.01"))
FX = D(84)


def fill(
    *,
    price: Decimal,
    size: int,
    fee_paise: int = 0,
    gst_paise: int = 0,
    liquidity: str = "taker",
    at_offset: int = 0,
    cid: str = "FT-1124-0047",
) -> VenueFill:
    return VenueFill(
        venue_fill_id=f"fill-{cid}-{at_offset}",
        client_order_id=cid,
        instrument_id=GOLD.instrument_id,
        price=price,
        size_contracts=size,
        fee_usd=D(0),
        fee_paise=Paise(fee_paise),
        gst_paise=Paise(gst_paise),
        liquidity=liquidity,  # type: ignore[arg-type]
        fx_rate=FX,
        ts=START + timedelta(seconds=at_offset),
    )


def opened() -> TradeResult:
    result = TradeResult(user_id=TEST_USER, instrument_id=GOLD.instrument_id)
    result.apply_fill(
        fill(price=D(2000), size=10, fee_paise=840, gst_paise=151),
        side="long",
        role="entry",
        cause="card",
        contract_value=GOLD.contract_value,
    )
    return result


def test_an_entry_fill_opens_the_position_at_its_price() -> None:
    result = opened()
    assert result.is_open
    assert result.size_contracts == 10
    assert result.avg_entry == D(2000)
    assert result.peak_contracts == 10
    assert result.opened_at == START


def test_costs_accumulate_as_positive_paise_whichever_leg_pays_them() -> None:
    """``fees_paise >= 0`` is a CHECK. A cost is a positive magnitude here."""
    result = opened()
    result.apply_fill(
        fill(price=D(1900), size=10, fee_paise=798, gst_paise=144, at_offset=60, cid="FT-S"),
        side="short",
        role="stop",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    assert int(result.fees_paise) == 840 + 798
    assert int(result.gst_paise) == 151 + 144
    assert int(result.fees_paise) > 0
    assert int(result.gst_paise) > 0


def test_a_stop_out_closes_the_position_and_records_the_exit() -> None:
    result = opened()
    result.apply_fill(
        fill(price=D(1900), size=10, at_offset=60, cid="FT-S"),
        side="short",
        role="stop",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    assert not result.is_open
    assert result.size_contracts == 0
    assert result.exit_price == D(1900)
    assert result.exit_reason == "stop"
    assert result.closed_at == START + timedelta(seconds=60)
    # 100 points x 0.01 contract value x 10 contracts = -10 USD at 84 = -840 rupees.
    assert int(result.realised_paise) == -84_000


def test_a_winning_target_is_positive_realised() -> None:
    result = opened()
    result.apply_fill(
        fill(price=D(2100), size=10, at_offset=60, cid="FT-T"),
        side="short",
        role="target",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    assert int(result.realised_paise) == 84_000
    assert result.exit_reason == "target"


def test_net_is_realised_less_the_three_costs() -> None:
    """The one figure Module 6 shows. It is arithmetic, so it is tested here."""
    result = opened()
    result.apply_fill(
        fill(price=D(2100), size=10, fee_paise=882, gst_paise=159, at_offset=60, cid="FT-T"),
        side="short",
        role="target",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    result.apply_funding(Paise(-200))
    expected = 84_000 - (840 + 882) - (151 + 159) - 200
    assert int(result.net_paise) == expected


def test_funding_is_stored_as_what_it_cost_even_when_he_was_paid() -> None:
    """``funding_paise >= 0`` is a CHECK, and funding goes either way.

    Being paid funding is a credit on the wallet and reduces the cost of the
    trade. The column cannot hold a negative, so a credit nets off against
    charges already accrued rather than pushing the column below zero.
    """
    result = opened()
    result.apply_funding(Paise(-500))
    assert int(result.funding_paise) == 500
    result.apply_funding(Paise(300))
    assert int(result.funding_paise) == 200
    result.apply_funding(Paise(1000))
    assert int(result.funding_paise) == 0


def test_peak_contracts_survives_the_close() -> None:
    """``size_contracts`` is zero once closed, so the export reads the peak."""
    result = opened()
    result.apply_fill(
        fill(price=D(2010), size=5, at_offset=30, cid="FT-A"),
        side="long",
        role="entry",
        cause="card",
        contract_value=GOLD.contract_value,
    )
    assert result.peak_contracts == 15
    result.apply_fill(
        fill(price=D(1900), size=15, at_offset=60, cid="FT-S"),
        side="short",
        role="stop",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    assert result.size_contracts == 0
    assert result.peak_contracts == 15


def test_adding_to_a_position_averages_the_entry_and_does_not_realise() -> None:
    """D7: averaging down keeps one bracket and one position."""
    result = opened()
    result.apply_fill(
        fill(price=D(1900), size=10, at_offset=30, cid="FT-A"),
        side="long",
        role="entry",
        cause="card",
        contract_value=GOLD.contract_value,
    )
    assert result.size_contracts == 20
    assert result.avg_entry == D(1950)
    assert int(result.realised_paise) == 0
    assert result.is_open


def test_a_partial_close_realises_only_what_closed() -> None:
    result = opened()
    result.apply_fill(
        fill(price=D(1900), size=4, at_offset=60, cid="FT-S"),
        side="short",
        role="stop",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    assert result.is_open
    assert result.size_contracts == 6
    assert int(result.realised_paise) == -33_600
    assert result.exit_price is None
    assert result.exit_reason is None


def test_a_short_that_falls_is_a_profit() -> None:
    result = TradeResult(user_id=TEST_USER, instrument_id=GOLD.instrument_id)
    result.apply_fill(
        fill(price=D(2000), size=10),
        side="short",
        role="entry",
        cause="card",
        contract_value=GOLD.contract_value,
    )
    assert result.size_contracts == -10
    result.apply_fill(
        fill(price=D(1900), size=10, at_offset=60, cid="FT-S"),
        side="long",
        role="stop",
        cause="venue",
        contract_value=GOLD.contract_value,
    )
    assert int(result.realised_paise) == 84_000


@pytest.mark.parametrize(
    ("role", "cause", "liquidity", "expected"),
    [
        ("stop", "venue", "taker", "stop"),
        ("target", "venue", "maker", "target"),
        ("protective_stop", "reconciler", "taker", "stop"),
        ("close", "stop_all", "taker", "stop_button"),
        ("close", "tap", "taker", "manual"),
        ("close", "reconciler", "taker", "manual"),
        # A liquidation is a forced close whatever leg carried it, and K2 counts
        # it as two stop-outs — so it must not be filed as an ordinary stop.
        ("stop", "venue", "forced", "forced"),
        ("close", "stop_all", "forced", "forced"),
        ("close", "rule", "taker", "strategy"),
        ("stop", "rule", "taker", "stop"),
    ],
)
def test_the_exit_reason_comes_from_the_leg_and_the_cause(
    role: str, cause: str, liquidity: str, expected: str
) -> None:
    assert exit_reason_for(role=role, cause=cause, liquidity=liquidity) == expected  # type: ignore[arg-type]


def test_every_exit_reason_is_one_the_check_allows() -> None:
    """``positions_exit_reason_check`` (0023), so a wrong name is a failed insert."""
    allowed = {"stop", "target", "manual", "stop_button", "forced", "reset", "strategy"}
    for role in ("stop", "target", "close", "protective_stop", "entry"):
        for cause in ("card", "tap", "venue", "reconciler", "stop_all", "timer", "rule"):
            for liquidity in ("maker", "taker", "forced"):
                reason = exit_reason_for(role=role, cause=cause, liquidity=liquidity)  # type: ignore[arg-type]
                assert reason in allowed, (role, cause, liquidity, reason)


def test_a_reset_is_not_a_trading_outcome() -> None:
    """0023: ``reset`` is excluded from the bake-off, so it is set explicitly."""
    result = opened()
    result.close_for_reset(at=START + timedelta(hours=1), mark=D(1990))
    assert result.exit_reason == "reset"
    assert result.exit_price == D(1990)
    assert not result.is_open


def test_no_float_reaches_the_tally() -> None:
    """R10, as a guard at the boundary rather than only a repo-wide lint."""
    result = TradeResult(user_id=TEST_USER, instrument_id=GOLD.instrument_id)
    with pytest.raises(TypeError, match="Decimal"):
        result.apply_fill(
            fill(price=D(2000), size=1),
            side="long",
            role="entry",
            cause="card",
            contract_value=0.01,  # type: ignore[arg-type]
        )


def test_the_tally_knows_which_fills_it_has_already_seen() -> None:
    """A reconcile and the event stream both deliver the same fill (O4)."""
    result = opened()
    same = fill(price=D(2000), size=10, fee_paise=840, gst_paise=151)
    accepted = result.apply_fill(
        same, side="long", role="entry", cause="card", contract_value=GOLD.contract_value
    )
    assert accepted is False
    assert result.size_contracts == 10
    assert int(result.fees_paise) == 840


def test_an_unknown_instrument_on_a_fill_is_refused() -> None:
    result = TradeResult(user_id=TEST_USER, instrument_id=uuid4())
    with pytest.raises(ValueError, match="instrument"):
        result.apply_fill(
            fill(price=D(2000), size=1),
            side="long",
            role="entry",
            cause="card",
            contract_value=GOLD.contract_value,
        )


# --- one figure for "what this trade gave" -----------------------------------


def test_net_result_counts_each_fee_once_and_funding_as_a_cost() -> None:
    """The close preview, the close reply and the why page all read this.

    User testing: the preview said -Rs 5.07 (price move less the exit fee) and
    the why page said -Rs 0.90 (the price move alone, gross). The result is the
    price move less both fees, their GST and the funding the trade paid.
    """
    assert net_result_paise(realised=-90, fees=834, gst=150, funding=12) == -1086
    assert net_result_paise(realised=10_000, fees=0, gst=0, funding=0) == 10_000


def test_the_trade_results_net_is_the_shared_function() -> None:
    r = TradeResult(
        user_id=uuid4(),
        instrument_id=uuid4(),
        realised_paise=Paise(-90),
        fees_paise=Paise(834),
        gst_paise=Paise(150),
        funding_paise=Paise(12),
    )
    assert int(r.net_paise) == net_result_paise(realised=-90, fees=834, gst=150, funding=12)
