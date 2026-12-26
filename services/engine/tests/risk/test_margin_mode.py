"""Margin mode in the risk engine: checks 3 and 4, and the digest.

Written before the checks changed (CLAUDE.md: test first on the money path).

What these pin:

- Isolated is the default and moves no existing number or digest.
- Check 3 reads the right backing for the mode.
- Check 4 does not quietly stop applying in cross. Its decided meaning: the 20%
  floor is unchanged, and in cross the reserve is also walled off from the
  forced close, so the spare is real in both modes.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from fortitude_core.audit import payload_hash
from fortitude_core.money import Paise
from fortitude_engine.risk import check
from fortitude_engine.risk.checks import forced_close_price
from fortitude_engine.risk.engine import intent_digest
from fortitude_engine.testing import (
    DEFAULT_BUDGET_PAISE,
    context_for,
    draft_for,
    spec_for,
)

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))
SMALL = Paise(300_000)  # Rs 3,000


def codes(draft: dict[str, object], context: dict[str, object] | None = None) -> tuple[str, ...]:
    return check(draft_for(GOLD, **draft), context_for(GOLD, **(context or {})), "card_build").codes


def small_account() -> dict[str, object]:
    return {"equity_paise": SMALL, "account_equity_paise": SMALL}


# --- the default ------------------------------------------------------------


def test_a_draft_is_isolated_unless_the_trader_chose_cross() -> None:
    assert draft_for(GOLD).margin_mode == "isolated"


def test_the_isolated_digest_is_the_digest_it_always_was() -> None:
    draft = draft_for(GOLD)
    before = payload_hash(
        {
            "user_id": str(draft.user_id),
            "instrument_id": str(draft.instrument_id),
            "side": draft.side,
            "order_type": draft.order_type,
            "entry": str(draft.entry),
            "stop": str(draft.stop),
            "target": None,
            "size_contracts": draft.size_contracts,
            "leverage": str(draft.leverage),
            "max_loss_paise": int(draft.max_loss_paise),
            "signal_key": draft.signal_key,
            "owner_kind": draft.owner_kind,
            "owner_id": None,
            "hold_days": str(draft.hold_days),
            "marketable": draft.marketable,
            "is_exit": draft.is_exit,
        }
    )
    assert intent_digest(draft) == before


def test_cross_is_a_different_intent_so_pre_send_cannot_swap_the_mode() -> None:
    assert intent_digest(draft_for(GOLD, margin_mode="cross")) != intent_digest(draft_for(GOLD))


# --- check 3 ----------------------------------------------------------------


def test_isolated_forced_close_is_unchanged() -> None:
    # 5x on 2000 with 0.5% maintenance: 2000 * (1 - 0.2 + 0.005) = 1610.
    assert forced_close_price(draft_for(GOLD, leverage=D(5)), context_for(GOLD), D(5)) == D("1610")


def test_cross_pushes_the_forced_close_further_than_isolated() -> None:
    iso = forced_close_price(draft_for(GOLD, side="short"), context_for(GOLD), D(3))
    crs = forced_close_price(
        draft_for(GOLD, side="short", margin_mode="cross"), context_for(GOLD), D(3)
    )
    assert crs > iso > D(2000)


def test_a_stop_isolated_5x_refuses_passes_in_cross_because_the_forced_close_is_further() -> None:
    draft = {"leverage": D(5), "stop": D("1860"), "max_loss_paise": Paise(50_000)}
    assert "FORCED_CLOSE_TOO_NEAR" in codes(draft)
    assert "FORCED_CLOSE_TOO_NEAR" not in codes({**draft, "margin_mode": "cross"})


def test_cross_still_blocks_when_the_account_cannot_back_the_distance() -> None:
    # Rs 3,000 account: cross backing is Rs 2,400, only a little more than the
    # Rs 1,680 of margin. A 200-wide stop needs the forced close 600 away.
    draft = {"leverage": D(5), "stop": D("1800"), "margin_mode": "cross"}
    assert "FORCED_CLOSE_TOO_NEAR" in codes(draft, small_account())


def test_cross_is_never_nearer_than_isolated() -> None:
    for equity in (300_000, 700_000, 2_500_000, 10_000_000):
        context = context_for(GOLD, equity_paise=Paise(equity), account_equity_paise=Paise(equity))
        for side in ("long", "short"):
            for lev in (D(1), D(3), D(5)):
                iso = forced_close_price(draft_for(GOLD, side=side), context, lev)
                crs = forced_close_price(
                    draft_for(GOLD, side=side, margin_mode="cross"), context, lev
                )
                assert abs(D(2000) - crs) >= abs(D(2000) - iso), (equity, side, lev)


def test_cross_never_leans_on_the_reserve() -> None:
    """The loss at a cross forced close is less than equity minus the 20% wall."""
    context = context_for(GOLD)
    liq = forced_close_price(draft_for(GOLD, side="short", margin_mode="cross"), context, D(3))
    loss_usd = (liq - D(2000)) * D("0.01") * 5
    loss_paise = loss_usd * 84 * 100
    wall = DEFAULT_BUDGET_PAISE - DEFAULT_BUDGET_PAISE * 20 // 100
    assert loss_paise <= wall


def test_margin_held_by_other_trades_is_not_borrowed_by_a_cross_trade() -> None:
    free = forced_close_price(
        draft_for(GOLD, side="short", margin_mode="cross"), context_for(GOLD), D(3)
    )
    busy = forced_close_price(
        draft_for(GOLD, side="short", margin_mode="cross"),
        context_for(GOLD, locked_margin_paise=Paise(1_000_000)),
        D(3),
    )
    assert busy < free


def test_cross_with_no_size_falls_back_to_isolated_rather_than_dividing_by_zero() -> None:
    draft = draft_for(GOLD, size_contracts=0, margin_mode="cross")
    assert forced_close_price(draft, context_for(GOLD), D(3)) == forced_close_price(
        draft_for(GOLD, size_contracts=0), context_for(GOLD), D(3)
    )


def test_the_leverage_ceiling_applies_in_cross_too() -> None:
    assert "LEVERAGE_ABOVE_CAP" in codes({"leverage": D(6), "margin_mode": "cross"})


# --- check 4 ----------------------------------------------------------------


def test_cross_does_not_quietly_skip_the_twenty_percent_spare() -> None:
    assert "INSUFFICIENT_FREE_MARGIN" in codes({"margin_mode": "cross"}, small_account())


def test_cross_passes_with_the_spare_intact() -> None:
    assert "INSUFFICIENT_FREE_MARGIN" not in codes({"margin_mode": "cross"})


def test_the_verdict_of_check_4_is_the_same_in_both_modes() -> None:
    for equity in (300_000, 450_000, 800_000, 2_500_000):
        for locked in (0, 500_000, 2_200_000):
            context = {
                "equity_paise": Paise(equity),
                "account_equity_paise": Paise(equity),
                "locked_margin_paise": Paise(locked),
            }
            iso = "INSUFFICIENT_FREE_MARGIN" in codes({}, context)
            crs = "INSUFFICIENT_FREE_MARGIN" in codes({"margin_mode": "cross"}, context)
            assert iso == crs, (equity, locked)


@pytest.mark.parametrize("key", ["locked_margin_paise", "in_flight_margin_paise"])
def test_other_trades_margin_counts_against_the_spare_in_cross(key: str) -> None:
    assert "INSUFFICIENT_FREE_MARGIN" in codes(
        {"margin_mode": "cross"},
        {"equity_paise": Paise(DEFAULT_BUDGET_PAISE), key: Paise(2_200_000)},
    )


def test_the_cross_block_says_the_money_backs_the_other_trades_too() -> None:
    decision = check(
        draft_for(GOLD, margin_mode="cross"), context_for(GOLD, **small_account()), "card_build"
    )
    result = next(r for r in decision.blocking if r.reason_code == "INSUFFICIENT_FREE_MARGIN")
    assert result.message is not None
    assert "₹" in result.message
    assert "20%" in result.message
    assert "all your trades" in result.message
    assert result.values["margin_mode"] == "cross"


def test_isolated_block_sentence_is_unchanged() -> None:
    decision = check(draft_for(GOLD), context_for(GOLD, **small_account()), "card_build")
    result = next(r for r in decision.blocking if r.reason_code == "INSUFFICIENT_FREE_MARGIN")
    assert result.message is not None
    assert result.message.endswith("which is 20% of your account.")
    assert "margin_mode" not in result.values


def test_a_pass_in_cross_records_what_backs_it() -> None:
    decision = check(draft_for(GOLD, margin_mode="cross"), context_for(GOLD), "card_build")
    result = next(r for r in decision.results if r.check == 4)
    assert result.passed
    assert result.values["margin_mode"] == "cross"
    assert int(result.values["cross_backing_paise"]) == DEFAULT_BUDGET_PAISE * 80 // 100
