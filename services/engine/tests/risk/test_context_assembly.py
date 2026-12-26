"""Market hours and instrument ownership are computed, not handed in.

RECONCILE item 6, first bullet. Module 2's risk context took ``market_open`` and
``instrument_owner`` as parameters because ``fortitude_core.market_hours`` did
not exist when it was written. It does now, with the NYSE holiday table behind
it, and ``instrument_owners`` is a real table.

The half that needs a database — reading ``market_holidays`` and
``instrument_owners`` — is in ``tests/pg/test_risk_context_pg.py``. Everything
here is the pure part: given a profile, an instant and a calendar, is the market
open, and does a shut one block an entry while leaving an exit alone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.market_hours import ClosedReason, MarketHolidays
from fortitude_engine.risk import check
from fortitude_engine.risk.context import gate_for
from fortitude_engine.risk.types import InstrumentGate
from fortitude_engine.testing import context_for, draft_for, spec_for

D = Decimal

#: Silver follows the US equity session (it tracks the SLV fund).
SILVER = spec_for("SLVONUSD", market_hours_profile="us_equity")
GOLD = spec_for("XAUTUSD", market_hours_profile="gold_24x5")
FAKE = spec_for("FAKEUSD", market_hours_profile="always")

#: Thanksgiving 2026 is Thu 26 Nov; the NYSE half day is Fri 27 Nov, 13:00.
THANKSGIVING = date(2026, 11, 26)
HALF_DAY = date(2026, 11, 27)
NYSE = MarketHolidays(
    closed=frozenset({THANKSGIVING}),
    early_closes={HALF_DAY: time(13, 0)},
)


#: 14:30 UTC is 09:30 New York in November (EST, UTC-5).
def ny(day: int, hour: int, minute: int = 0) -> datetime:
    """A November 2026 instant, given in UTC from a New York wall clock."""
    return datetime(2026, 11, day, hour + 5, minute, tzinfo=UTC)


def test_a_normal_session_is_open() -> None:
    gate = gate_for(SILVER, at=ny(24, 10), holidays=NYSE)
    assert gate.market_open
    assert gate.closed_reason is None


def test_a_nyse_holiday_is_shut_even_though_it_is_a_weekday() -> None:
    """The calendar is the point. Without it Thanksgiving reads as a Thursday."""
    gate = gate_for(SILVER, at=ny(26, 10), holidays=NYSE)
    assert not gate.market_open
    assert gate.closed_reason is ClosedReason.HOLIDAY
    assert gate.next_open_utc is not None


def test_the_same_instant_with_no_calendar_would_have_read_as_open() -> None:
    """Which is why the calendar is loaded rather than defaulted to empty."""
    assert gate_for(SILVER, at=ny(26, 10), holidays=MarketHolidays()).market_open


def test_a_half_day_shuts_at_one_in_the_afternoon() -> None:
    assert gate_for(SILVER, at=ny(27, 12, 59), holidays=NYSE).market_open
    shut = gate_for(SILVER, at=ny(27, 13, 1), holidays=NYSE)
    assert not shut.market_open
    assert shut.closed_reason is ClosedReason.AFTER_CLOSE


def test_gold_trades_through_the_us_close_and_stops_at_the_weekend() -> None:
    """Gold tracks the metal, not a fund, so it keeps its own calendar."""
    assert gate_for(GOLD, at=ny(26, 10), holidays=NYSE).market_open
    assert not gate_for(GOLD, at=ny(28, 10), holidays=NYSE).market_open


def test_the_always_profile_needs_no_calendar() -> None:
    assert gate_for(FAKE, at=ny(28, 3), holidays=MarketHolidays()).market_open


def test_an_unknown_profile_fails_closed_rather_than_raising_at_the_caller() -> None:
    """Rule 11. A profile the schema CHECK should have stopped still blocks.

    ``fortitude_core.market_hours.market_status`` raises on an unknown profile,
    which is right for a pure function and wrong for the thing assembling a risk
    context: an exception here would take out the exits too.
    """
    broken = spec_for("WEIRDUSD")
    object.__setattr__(broken, "market_hours_profile", "lunar_cycle")
    gate = gate_for(broken, at=ny(24, 10), holidays=NYSE)
    assert not gate.market_open
    assert gate.closed_reason is ClosedReason.HOLIDAY
    assert gate.detail is not None
    assert "lunar_cycle" in gate.detail


def test_a_shut_market_blocks_an_entry() -> None:
    gate = gate_for(SILVER, at=ny(26, 10), holidays=NYSE)
    decision = check(draft_for(SILVER), context_for(SILVER, gate=gate), "card_build")
    assert "MARKET_SHUT" in decision.codes
    # D2: market hours is a hard block and can never become a confirm card.
    assert not decision.approvable


def test_a_shut_market_does_not_block_an_exit() -> None:
    """R13 / rule 11: nothing blocks a cancel, a stop or a reduce-only close."""
    gate = gate_for(SILVER, at=ny(26, 10), holidays=NYSE)
    exit_draft = draft_for(SILVER, is_exit=True)
    decision = check(exit_draft, context_for(SILVER, gate=gate), "pre_send")
    assert "MARKET_SHUT" not in decision.codes
    assert decision.passed


def test_an_instrument_owned_by_something_else_blocks_and_names_the_owner() -> None:
    other = uuid4()
    gate = InstrumentGate(market_open=True, instrument_owner=("strategy_run", other))
    decision = check(draft_for(GOLD), context_for(GOLD, gate=gate), "card_build")
    assert "WRONG_OWNER" in decision.codes


def test_the_same_owner_is_not_a_breach() -> None:
    gate = InstrumentGate(market_open=True, instrument_owner=("manual", None))
    decision = check(draft_for(GOLD), context_for(GOLD, gate=gate), "card_build")
    assert "WRONG_OWNER" not in decision.codes


def test_no_owner_row_is_not_a_breach_either() -> None:
    """An unowned instrument is free, which is different from owned by nobody."""
    gate = InstrumentGate(market_open=True, instrument_owner=None)
    decision = check(draft_for(GOLD), context_for(GOLD, gate=gate), "card_build")
    assert "WRONG_OWNER" not in decision.codes


def test_a_context_cannot_be_built_without_stating_the_gate() -> None:
    """The two figures are computed, so there is no default to fall back to.

    Before RECONCILE item 6 these were ``market_open: bool = True`` and
    ``instrument_owner: ... = None`` — a fail-**open** default on the one check
    that stops a trade being placed into a shut market.
    """
    from fortitude_engine.risk.types import RiskContext

    with pytest.raises(TypeError):
        RiskContext(  # type: ignore[call-arg]
            now=ny(24, 10),
            spec=GOLD,
            limits=context_for(GOLD).limits,
        )
