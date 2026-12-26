"""The one sentence a block gives is the true cause, with the figure compared (rule 5).

User testing found three kinds of untrue sentence:

- a Rs 5,000 risk on a Rs 25,000 account (per-trade limit Rs 500) was answered
  with the account limit and "Everything is paused until 05:30" - nothing was
  paused, and the cause he would recognise is the per-trade limit;
- a typed Rs 501 was answered "That risks Rs 501" while the card showed the
  sized Rs 476, without saying the Rs 501 was what he asked for;
- after STOP, a manual trader was told to "Resume a strategy".
"""

from __future__ import annotations

from decimal import Decimal

from fortitude_core.money import Paise
from fortitude_engine.risk import check
from fortitude_engine.risk.types import GuardState
from fortitude_engine.testing import context_for, draft_for, spec_for

GOLD = spec_for("GOLD", contract_value=Decimal("0.01"), tick_size=Decimal("0.05"))


def message(draft: dict[str, object] | None = None, ctx: dict[str, object] | None = None) -> str:
    decision = check(
        draft_for(GOLD, **(draft or {})), context_for(GOLD, **(ctx or {})), "card_build"
    )
    assert not decision.passed
    return decision.message or ""


def test_a_risk_ten_times_the_limit_names_the_per_trade_limit_not_a_pause() -> None:
    decision = check(
        draft_for(GOLD, max_loss_paise=Paise(500_000), size_contracts=50),
        context_for(GOLD),
        "card_build",
    )
    # Every limit it breaks is still recorded...
    assert {"OVER_PER_TRADE_LIMIT", "DAILY_LOSS_LIMIT"} <= set(decision.codes)
    # ...and he is told the one he set for this trade, with its figure.
    assert decision.message == "You asked to risk ₹5,000, above your ₹500 limit for one trade."
    assert "paused" not in (decision.message or "").lower()


def test_the_typed_figure_is_the_one_quoted_and_compared() -> None:
    assert message({"max_loss_paise": Paise(50_100)}) == (
        "You asked to risk ₹501, above your ₹500 limit for one trade."
    )


def test_a_budget_this_trade_would_pass_does_not_say_paused() -> None:
    text = message({"max_loss_paise": Paise(40_000)}, {"realised_loss_today_paise": Paise(100_000)})
    assert text == (
        "That risks ₹400; with today's losses of ₹1,000 it would pass your ₹1,250 daily limit."
    )


def test_a_budget_already_used_up_says_paused_and_comes_first() -> None:
    """Then trading really is paused, whatever this trade risks."""
    text = message(
        {"max_loss_paise": Paise(500_000)}, {"realised_loss_today_paise": Paise(125_000)}
    )
    assert (
        text == "Today's losses of ₹1,250 have reached your ₹1,250 daily limit. Paused until 05:30."
    )


def test_the_account_limit_says_paused_only_when_it_is_reached() -> None:
    not_yet = message(
        {"max_loss_paise": Paise(40_000)}, {"account_loss_today_paise": Paise(190_000)}
    )
    assert "paused" not in not_yet.lower()
    assert "₹2,000 account limit" in not_yet
    reached = message(
        {"max_loss_paise": Paise(40_000)}, {"account_loss_today_paise": Paise(200_000)}
    )
    assert reached.endswith("Everything is paused until 05:30.")


def test_the_total_limit_quotes_its_figures() -> None:
    text = message({"max_loss_paise": Paise(40_000)}, {"total_loss_paise": Paise(360_000)})
    assert (
        text
        == "That risks ₹400; with total losses of ₹3,600 it would pass your ₹3,750 total limit."
    )


def test_stop_engaged_points_at_the_stop_page_not_a_strategy() -> None:
    text = message(ctx={"stopped": True})
    assert "strategy" not in text.lower()
    assert text == (
        "Trading is paused by STOP. Turn it back on from the STOP page: Let me place trades again."
    )


def test_stopouts_still_come_before_the_per_trade_limit() -> None:
    text = message({"max_loss_paise": Paise(500_000)}, {"guard": GuardState(stopouts_today=2)})
    assert text.startswith("2 stops today")
