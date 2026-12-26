"""One test per row of the limits table: it blocks at the boundary and passes
one unit under (spec, K1 acceptance test 1; PRD test 6).

The rows are the nine limits he signs. Each is checked through the risk engine
rather than by reading the dataclass, because the limit that matters is the one
the engine enforces.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.money import Paise
from fortitude_engine.risk import check, default_limits
from fortitude_engine.risk.limits import (
    AGENT_EXPIRY_DAYS,
    DEFAULT_EXPIRY_DAYS,
    LimitsTooLoose,
    tighten_only,
)
from fortitude_engine.risk.types import GuardState, Limits
from fortitude_engine.testing import (
    START,
    context_for,
    draft_for,
    limits_for,
    spec_for,
)

D = Decimal
GOLD = spec_for("GOLD", contract_value=D("0.01"))


def blocked(**kwargs: object) -> tuple[str, ...]:
    draft = draft_for(GOLD, **kwargs.pop("draft", {}))  # type: ignore[arg-type]
    context = context_for(GOLD, **kwargs.pop("context", {}))  # type: ignore[arg-type]
    assert not kwargs
    return check(draft, context, "card_build").codes


# --- row 1: one owner per instrument ---------------------------------------


def test_one_owner_per_instrument() -> None:
    assert "WRONG_OWNER" in blocked(
        context={"instrument_owner": ("agent", uuid4())},
        draft={"owner_kind": "manual", "owner_id": None},
    )
    assert "WRONG_OWNER" not in blocked(context={"instrument_owner": None})


# --- row 2: most he'll lose per trade, 2% of budget ------------------------


def test_per_trade_limit_is_two_percent_of_budget() -> None:
    # Rs 25,000 budget -> Rs 500.
    assert "OVER_PER_TRADE_LIMIT" in blocked(draft={"max_loss_paise": Paise(50_001)})
    assert "OVER_PER_TRADE_LIMIT" not in blocked(draft={"max_loss_paise": Paise(50_000)})


def test_a_tightened_per_trade_limit_binds() -> None:
    tight = limits_for(per_trade_loss_bps=100)  # 1% -> Rs 250
    assert "OVER_PER_TRADE_LIMIT" in blocked(
        draft={"max_loss_paise": Paise(25_100)}, context={"limits": tight}
    )


# --- row 3: daily loss limit, 5% of budget ---------------------------------


def test_daily_loss_limit_is_five_percent_of_budget() -> None:
    # Rs 1,250 daily. Rs 750 already lost plus Rs 500 at risk is Rs 1,250.
    assert "DAILY_LOSS_LIMIT" not in blocked(context={"realised_loss_today_paise": Paise(75_000)})
    assert "DAILY_LOSS_LIMIT" in blocked(context={"realised_loss_today_paise": Paise(75_100)})


# --- row 4: total loss limit, 15% of budget --------------------------------


def test_total_loss_limit_is_fifteen_percent_of_budget() -> None:
    # Rs 3,750 total. Rs 3,250 lost plus Rs 500 at risk is exactly the limit.
    assert "TOTAL_LOSS_LIMIT" not in blocked(context={"total_loss_paise": Paise(325_000)})
    assert "TOTAL_LOSS_LIMIT" in blocked(context={"total_loss_paise": Paise(325_100)})


# --- row 5: account daily loss limit, 8% of the paper account --------------


def test_account_daily_loss_limit_is_eight_percent_of_the_account() -> None:
    # 8% of Rs 25,000 is Rs 2,000. Rs 1,500 plus Rs 500 is exactly that.
    assert "ACCOUNT_DAILY_LOSS_LIMIT" not in blocked(
        context={"account_loss_today_paise": Paise(150_000)}
    )
    assert "ACCOUNT_DAILY_LOSS_LIMIT" in blocked(
        context={"account_loss_today_paise": Paise(150_100)}
    )


# --- row 6: maximum leverage ----------------------------------------------


def test_maximum_leverage_is_five() -> None:
    assert "LEVERAGE_ABOVE_CAP" in blocked(draft={"leverage": D("5.5")})
    assert "LEVERAGE_ABOVE_CAP" not in blocked(draft={"leverage": D(5)})


def test_the_venue_cap_binds_when_it_is_lower() -> None:
    capped = spec_for("MINI", contract_value=D("0.01"), max_leverage_venue=D(2))
    decision = check(draft_for(capped, leverage=D(3)), context_for(capped), "card_build")
    assert "LEVERAGE_ABOVE_CAP" in decision.codes


# --- rows 7 and 8: open positions and trades per day ----------------------


def test_open_positions_limit_is_three() -> None:
    assert "TOO_MANY_OPEN_POSITIONS" in blocked(context={"open_positions": 3})
    assert "TOO_MANY_OPEN_POSITIONS" not in blocked(context={"open_positions": 2})


def test_trades_per_day_limit_is_five() -> None:
    assert "TOO_MANY_TRADES_TODAY" in blocked(context={"entries_today": 5})
    assert "TOO_MANY_TRADES_TODAY" not in blocked(context={"entries_today": 4})


# --- row 9: market hours --------------------------------------------------


def test_market_hours_block_new_entries() -> None:
    assert "MARKET_SHUT" in blocked(context={"market_open": False})
    assert "MARKET_SHUT" not in blocked(context={"market_open": True})


# --- row 10: expiry -------------------------------------------------------


def test_expiry_pauses_the_owner_on_the_second_it_passes() -> None:
    on_the_second = limits_for(expires_at=START)
    assert "LIMITS_EXPIRED" in blocked(context={"limits": on_the_second})
    one_second_left = limits_for(expires_at=START + timedelta(seconds=1))
    assert "LIMITS_EXPIRED" not in blocked(context={"limits": one_second_left})


def test_expiry_never_blocks_an_exit_so_open_stops_remain() -> None:
    decision = check(
        draft_for(GOLD, is_exit=True),
        context_for(GOLD, limits=limits_for(expires_at=START)),
        "pre_send",
    )
    assert decision.passed


def test_default_expiry_is_thirty_days_and_fourteen_for_an_agent() -> None:
    manual = default_limits(Paise(2_500_000), signed_at=START)
    agent = default_limits(Paise(2_500_000), scope="agent", signed_at=START)
    assert manual.expires_at == START + timedelta(days=DEFAULT_EXPIRY_DAYS)
    assert agent.expires_at == START + timedelta(days=AGENT_EXPIRY_DAYS)


# --- tighten-only ---------------------------------------------------------


def test_a_looser_per_trade_limit_is_refused() -> None:
    current = limits_for(per_trade_loss_bps=100)
    with pytest.raises(LimitsTooLoose, match="per_trade_loss_bps"):
        tighten_only(current, limits_for(per_trade_loss_bps=150))


def test_a_value_above_the_default_is_refused_even_from_the_default() -> None:
    current = limits_for()
    with pytest.raises(LimitsTooLoose, match="daily_loss_bps"):
        tighten_only(current, limits_for(daily_loss_bps=600))


def test_a_shorter_cooldown_is_refused_because_shorter_is_looser() -> None:
    current = limits_for(cooldown_after_stop_min=45)
    with pytest.raises(LimitsTooLoose, match="cooldown_after_stop_min"):
        tighten_only(current, limits_for(cooldown_after_stop_min=30))


def test_a_cooldown_below_the_floor_is_refused() -> None:
    with pytest.raises(LimitsTooLoose, match="cooldown_after_stop_min"):
        tighten_only(limits_for(), limits_for(cooldown_after_stop_min=5))


def test_more_stop_outs_allowed_is_refused() -> None:
    current = limits_for(max_stopouts_per_day=1)
    with pytest.raises(LimitsTooLoose, match="max_stopouts_per_day"):
        tighten_only(current, limits_for(max_stopouts_per_day=2))


def test_higher_leverage_is_refused() -> None:
    current = limits_for(max_leverage=D(2))
    with pytest.raises(LimitsTooLoose, match="max_leverage"):
        tighten_only(current, limits_for(max_leverage=D(3)))


def test_more_open_positions_is_refused() -> None:
    current = limits_for(max_open_positions=1)
    with pytest.raises(LimitsTooLoose, match="max_open_positions"):
        tighten_only(current, limits_for(max_open_positions=2))


def test_a_zero_budget_is_refused() -> None:
    with pytest.raises(LimitsTooLoose, match="budget"):
        tighten_only(limits_for(), Limits(budget_paise=Paise(0)))


def test_tightening_every_field_at_once_is_accepted_and_bumps_the_version() -> None:
    current = limits_for()
    tighter = limits_for(
        per_trade_loss_bps=100,
        daily_loss_bps=250,
        total_loss_bps=1000,
        account_daily_loss_bps=400,
        max_leverage=D(2),
        max_open_positions=1,
        max_trades_per_day=2,
        max_stopouts_per_day=1,
        cooldown_after_stop_min=60,
    )
    signed = tighten_only(current, tighter)
    assert signed.version == current.version + 1
    assert signed.max_leverage == D(2)


def test_the_tightened_guards_bind_in_the_engine() -> None:
    tight = limits_for(max_stopouts_per_day=1, cooldown_after_stop_min=60)
    assert "TOO_MANY_STOPOUTS" in blocked(
        context={"limits": tight, "guard": GuardState(stopouts_today=1)}
    )
    assert "COOLDOWN_ACTIVE" in blocked(
        context={
            "limits": tight,
            "guard": GuardState(last_stop_at=START - timedelta(minutes=45)),
        }
    )
