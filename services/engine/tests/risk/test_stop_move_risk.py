"""A stop move is an order change, so the risk engine runs on it (rule 5).

User testing found a gold stop moved from $3774 to $3000: the trade's rupees at
risk went from Rs 491 to Rs 3,905 on a Rs 25,000 account whose per-trade limit
is Rs 500, and nothing stopped it. The rules:

- moving the stop **closer** to the price never blocks (rule 11: nothing blocks
  a risk-reducing action);
- moving it **further** must pass the per-trade and the loss-budget checks an
  entry would, on the loss the code computes from the new stop;
- a refusal is one plain, rupee-first sentence.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fortitude_core.money import Paise
from fortitude_engine.risk import StopMoveDraft, check_stop_move
from fortitude_engine.risk.types import GuardState
from fortitude_engine.testing import START, TEST_USER, context_for, limits_for, spec_for

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"), tick_size=D("0.05"))


def move(**overrides: object) -> StopMoveDraft:
    base: dict[str, object] = {
        "user_id": TEST_USER,
        "instrument_id": GOLD.instrument_id,
        "side": "long",
        "previous_stop": D("3774"),
        "new_stop": D("3000"),
        "previous_loss_paise": Paise(49_100),
        "new_loss_paise": Paise(390_500),
    }
    base.update(overrides)
    return StopMoveDraft(**base)  # type: ignore[arg-type]


def test_the_tester_case_is_refused_with_the_rupee_sentence() -> None:
    decision = check_stop_move(move(), context_for(GOLD), "card_build")
    assert not decision.passed
    assert "OVER_PER_TRADE_LIMIT" in decision.codes
    assert decision.message == "That stop would risk ₹3,905 on this trade; your limit is ₹500."
    assert decision.approvable is False


def test_the_daily_limit_is_checked_too() -> None:
    # Rs 400 at the new stop is inside the Rs 500 per-trade limit, but Rs 1,000
    # already lost today plus Rs 400 passes the Rs 1,250 daily limit.
    decision = check_stop_move(
        move(new_loss_paise=Paise(40_000)),
        context_for(GOLD, realised_loss_today_paise=Paise(100_000)),
        "card_build",
    )
    assert decision.codes == ("DAILY_LOSS_LIMIT",)
    assert decision.message is not None
    assert decision.message.startswith("That stop would risk ₹400")
    assert "₹1,250 daily limit" in decision.message
    assert "paused" not in decision.message.lower()


def test_a_widen_inside_every_limit_passes() -> None:
    decision = check_stop_move(move(new_loss_paise=Paise(45_000)), context_for(GOLD), "pre_send")
    assert decision.passed, decision.codes
    assert decision.phase == "pre_send"
    names = {r.name for r in decision.results}
    assert "size_and_per_trade_limit" in names and "loss_budgets_and_stopouts" in names


def test_moving_it_closer_is_never_blocked_even_over_every_limit() -> None:
    """Rule 11. Over the limit, stopped, stale price, no context: still allowed."""
    closer = move(previous_stop=D("3000"), new_stop=D("3774"), new_loss_paise=Paise(390_000))
    ctx = context_for(GOLD, stopped=True, mark_age_seconds=300, fx_rate=None)
    for context in (ctx, None):
        decision = check_stop_move(closer, context, "card_build")
        assert decision.passed
        assert [r.name for r in decision.results] == ["stop_closer_never_blocked"]


def test_closer_for_a_short_is_down() -> None:
    short = move(
        side="short",
        previous_stop=D("2100"),
        new_stop=D("2050"),
        previous_loss_paise=Paise(90_000),
        new_loss_paise=Paise(60_000),
    )
    assert short.widens is False
    assert check_stop_move(short, context_for(GOLD), "card_build").passed
    wider = move(side="short", previous_stop=D("2050"), new_stop=D("2100"))
    assert wider.widens is True


def test_a_widen_fails_closed_without_a_context_or_a_figure() -> None:
    no_ctx = check_stop_move(move(), None, "card_build")
    assert no_ctx.codes == ("NO_RISK_CONTEXT",)
    assert "stop stays where it was" in (no_ctx.message or "")
    no_figure = check_stop_move(move(new_loss_paise=None), context_for(GOLD), "card_build")
    assert "NO_FX" in no_figure.codes


def test_a_widen_on_a_stale_price_or_while_stopped_is_refused() -> None:
    small = move(new_loss_paise=Paise(45_000))
    stale = check_stop_move(small, context_for(GOLD, mark_age_seconds=45), "card_build")
    assert "STALE_PRICE" in stale.codes
    assert "closer to the price" in (stale.message or "")
    stopped = check_stop_move(small, context_for(GOLD, stopped=True), "card_build")
    assert "STOPPED" in stopped.codes
    assert "closer to the price" in (stopped.message or "")


def test_expired_limits_refuse_a_widen() -> None:
    expired = limits_for(expires_at=START - timedelta(seconds=1))
    decision = check_stop_move(
        move(new_loss_paise=Paise(45_000)), context_for(GOLD, limits=expired), "card_build"
    )
    assert "LIMITS_EXPIRED" in decision.codes


def test_the_account_and_total_limits_are_checked() -> None:
    small = move(new_loss_paise=Paise(45_000))
    account = check_stop_move(
        small, context_for(GOLD, account_loss_today_paise=Paise(190_000)), "card_build"
    )
    assert "ACCOUNT_DAILY_LOSS_LIMIT" in account.codes
    assert "paused" not in (account.message or "").lower()
    total = check_stop_move(small, context_for(GOLD, total_loss_paise=Paise(360_000)), "card_build")
    assert "TOTAL_LOSS_LIMIT" in total.codes


def test_stopouts_do_not_block_a_stop_move() -> None:
    """The revenge guard is about new trades, not about the one he holds."""
    ctx = context_for(GOLD, guard=GuardState(stopouts_today=5))
    assert check_stop_move(move(new_loss_paise=Paise(45_000)), ctx, "card_build").passed


def test_a_stop_that_locks_a_gain_is_not_counted_as_risk() -> None:
    gain = move(
        previous_stop=D("2100"),
        new_stop=D("2050"),
        previous_loss_paise=Paise(-9_000),
        new_loss_paise=Paise(-4_000),
    )
    ctx = context_for(GOLD, realised_loss_today_paise=Paise(124_000))
    assert check_stop_move(gain, ctx, "card_build").passed


def test_the_digest_is_stable_and_names_the_move() -> None:
    a = check_stop_move(move(), context_for(GOLD), "card_build")
    b = check_stop_move(move(), context_for(GOLD), "pre_send")
    assert a.intent_digest == b.intent_digest
    c = check_stop_move(move(new_stop=D("3001")), context_for(GOLD), "card_build")
    assert c.intent_digest != a.intent_digest
