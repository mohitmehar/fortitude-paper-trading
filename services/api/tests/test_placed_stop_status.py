"""What a placed order says about its stop: one honest sentence and one field.

User testing: a limit sell on oil at the market price answered "Your trade is
placed with its stop." and, under it, "Your stop is not confirmed yet." A
resting entry has no stop yet - the bracket's stop is placed the moment the
entry fills - so the first sentence was the untrue one.
"""

from __future__ import annotations

from uuid import uuid4

from fortitude_api import trade_copy
from fortitude_api.trade import placed_out
from fortitude_engine.trading.models import PlaceResult


def _placed(*, filled: int, protected: bool, placed: bool = True) -> PlaceResult:
    return PlaceResult(
        uuid4(),
        placed,
        None if placed else "STALE_PRICE",
        None if placed else "The price is 45 s old, so trading is paused.",
        "FT-1124-0001",
        "FT-1124-0001-S",
        None,
        protected,
        filled,
        None,
    )


def test_a_resting_entry_says_its_stop_goes_on_when_it_fills() -> None:
    out = placed_out(_placed(filled=0, protected=False))
    assert out.stop_status == "after_fill"
    assert out.message == trade_copy.PLACED_RESTING
    assert "with its stop" not in out.message


def test_a_filled_and_protected_entry_says_its_stop_is_in_place() -> None:
    out = placed_out(_placed(filled=5, protected=True))
    assert out.stop_status == "in_place"
    assert out.message == trade_copy.PLACED


def test_a_filled_entry_without_a_confirmed_stop_says_so() -> None:
    out = placed_out(_placed(filled=5, protected=False))
    assert out.stop_status == "not_confirmed"
    assert out.message == trade_copy.PLACED_STOP_PENDING
    assert "with its stop" not in out.message


def test_a_refused_order_has_no_stop_status() -> None:
    out = placed_out(_placed(filled=0, protected=False, placed=False))
    assert out.stop_status is None
    assert out.message == "The price is 45 s old, so trading is paused."
