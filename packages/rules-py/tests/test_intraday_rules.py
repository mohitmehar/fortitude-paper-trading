"""Q25: a rule with a clock, a weekday or the US session parses, reads back and backtests.

Every phrase the product used to refuse ("at the US close", "after 6 hours", "at 9:30",
"only on Mondays", a price change under a day) is now a rule. What stays refused is
refused for a stated reason.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from fortitude_rules.assemble import assemble
from fortitude_rules.backtest import run_version_backtest
from fortitude_rules.draft import Draft, draft_timeframe, to_spec
from fortitude_rules.editing import confirm_all, set_value
from fortitude_rules.provenance import Words
from fortitude_rules.readback import compile_readback
from fortitude_rules.testing import model_case, model_reply
from fortitude_rules.versions import StrategyVersion, confirm_draft
from fortitude_worker.lab.models import DailyBar
from fortitude_worker.lab.rules import validate_spec
from fortitude_worker.lab.testing_data import HAND_INSTRUMENT, random_walk

CLOSE = {"type": "us_session", "state": "closes"}
MONDAYS = {"type": "weekday", "days": ["mon"], "tz": "Asia/Kolkata"}


def parse(text: str, *cases: dict[str, Any]) -> Draft:
    result = assemble(model_reply(list(cases)), text)
    assert result.draft is not None
    return result.draft


def lines(draft: Draft) -> list[str]:
    card = compile_readback(draft)
    return [line["text"] for c in card["cases"] for line in c["lines"]]


# ---- what now parses -----------------------------------------------------------------------


def test_at_the_us_close_on_mondays_then_leave_after_six_hours() -> None:
    draft = parse(
        "Buy gold at the US close on Mondays, leave after 6 hours. Stop 1%, risk Rs 500.",
        model_case(entry=[CLOSE, MONDAYS], stop="1", hours=6, risk=500),
    )
    assert not draft.unsupported
    (case,) = draft.cases
    assert case.time_exit_hours == 6 and case.time_exit_days is None
    assert draft_timeframe(draft) == "1h"
    # His words name Monday and a stop, hours and rupees; the clock zone he never named is amber.
    assert case.amber == frozenset({"entry.1.tz"})
    text = lines(draft)
    assert "When the US market closes" in text
    assert "and it is Monday (India time)" in text
    assert "Leave after 6 hours" in text
    card = compile_readback(draft)
    assert any("hourly" in f for f in card["footer"])
    assert any("New York time" in f for f in card["footer"])


def test_at_nine_thirty_new_york_time_needs_fifteen_minute_bars() -> None:
    clock = {"type": "time_of_day", "op": "at", "time": "9:30", "tz": "New York"}
    draft = parse(
        "Buy the S&P 500 at 9:30 New York time. Stop 1%, target 2%, risk 500",
        model_case(inst="s&p 500", entry=[clock], stop="1", target="2", risk=500),
    )
    assert not draft.unsupported
    assert draft.cases[0].entry == (
        {"type": "time_of_day", "op": "at", "time": "09:30", "tz": "America/New_York"},
    )
    assert draft.cases[0].amber == frozenset()  # time, zone, stop, target, risk all said
    assert draft_timeframe(draft) == "15m"


def test_a_time_off_the_quarter_hour_is_refused_with_the_nearest_rule() -> None:
    clock = {"type": "time_of_day", "op": "at", "time": "09:07", "tz": "UTC"}
    draft = parse(
        "Buy gold at 9:07 UTC. Stop 1%, target 2%, risk 500",
        model_case(entry=[clock], stop="1", target="2", risk=500),
    )
    assert not draft.cases
    (item,) = draft.unsupported
    assert item.reason.value == "TIME_OR_SESSION_NOT_YET"
    assert item.nearest is not None
    assert item.nearest.entry[0]["time"] == "09:00"


def test_a_price_change_over_six_hours_is_a_rule_now() -> None:
    fall = {"type": "price_change", "window_hours": 6, "op": "<=", "pct": "-3"}
    draft = parse(
        "Buy gold if it falls 3% in 6 hours. Stop 1%, target 2%, risk 500",
        model_case(entry=[fall], stop="1", target="2", risk=500),
    )
    assert not draft.unsupported
    assert draft.cases[0].amber == frozenset()
    assert draft_timeframe(draft) == "1h"
    assert "price falls 3% or more in 6 hours" in lines(draft)[0]


def test_a_hold_of_forty_eight_hours_stays_a_daily_rule() -> None:
    draft = parse(
        "Buy gold when it falls 2% in a day, leave after 48 hours. Stop 1%, risk 500",
        model_case(stop="1", hours=48, risk=500),
    )
    assert draft.cases[0].time_exit_days == 2 and draft.cases[0].time_exit_hours is None
    assert draft_timeframe(draft) == "1d"


def test_an_hours_hold_the_trader_never_said_is_not_kept() -> None:
    draft = parse(
        "Buy gold when it falls 2% in a day. Stop 1%, target 3%, risk 500",
        model_case(stop="1", target="3", hours=6, risk=500),
    )
    assert draft.cases[0].time_exit_hours is None


def test_averages_on_intraday_bars_are_amber_so_he_sees_they_count_hours() -> None:
    avg = {"type": "ma", "kind": "sma", "period": 50, "op": "above"}
    draft = parse(
        "Buy gold at the US close when price is above the 50 average. Stop 1%, target 2%, risk 500",
        model_case(entry=[avg, CLOSE], stop="1", target="2", risk=500),
    )
    assert "entry.0.period" in draft.cases[0].amber
    assert "50-hour average" in lines(draft)[0]
    assert any("counts bars of that size" in f for f in compile_readback(draft)["footer"])


def test_a_daily_and_an_intraday_case_do_not_share_a_strategy() -> None:
    draft = parse(
        "Buy gold when it falls 2% in a day. Also buy gold at the US close. "
        "Stop 1%, target 2%, risk 500",
        model_case(stop="1", target="2", risk=500),
        model_case(entry=[CLOSE], stop="1", target="2", risk=500),
    )
    assert len(draft.cases) == 1 and draft_timeframe(draft) == "1d"
    assert any("daily prices or intraday" in u.detail for u in draft.unsupported)


def test_aliases_a_model_may_use_are_read() -> None:
    draft = parse(
        "Buy gold on Fridays at 14:00 UTC. Stop 1%, target 2%, risk 500",
        model_case(
            entry=[
                {"type": "day_of_week", "days": ["Friday"], "tz": "utc"},
                {"type": "time", "op": "at", "time": "14", "tz": "UTC"},
            ],
            stop="1",
            target="2",
            risk=500,
        ),
    )
    assert [c["type"] for c in draft.cases[0].entry] == ["weekday", "time_of_day"]
    assert draft.cases[0].entry[0]["days"] == ["fri"]
    assert draft.cases[0].entry[1]["time"] == "14:00"


def test_still_refused_with_a_reason_a_window_of_the_day() -> None:
    draft = parse(
        "Buy gold between 10 and 11 in the morning. Stop 1%, risk 500",
        model_case(entry=[{"type": "time_window", "from": "10:00", "to": "11:00"}], stop="1"),
    )
    assert not draft.cases
    assert draft.unsupported[0].reason.value == "TIME_OR_SESSION_NOT_YET"


# ---- his words ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hhmm", "stated"),
    [
        ("at 9:30 new york time", "09:30", True),
        ("at 2pm", "14:00", True),
        ("at 14:15", "14:15", True),
        ("at 9 am", "09:00", True),
        ("sometime in the afternoon", "14:00", False),
        ("at 9:30", "09:45", False),
    ],
)
def test_clock_stated(text: str, hhmm: str, stated: bool) -> None:
    assert Words(text).clock_stated(hhmm) is stated


def test_month_is_not_monday_and_weekdays_means_monday_to_friday() -> None:
    assert not Words("every month").days_named(["mon"])
    assert Words("only on weekdays").days_named(["mon", "tue", "wed", "thu", "fri"])
    assert Words("Mondays and Fridays").days_named(["mon", "fri"])
    assert not Words("on Mondays").days_named(["mon", "fri"])


# ---- tapping an amber value ------------------------------------------------------------------


def test_confirming_the_clock_zone_and_changing_the_weekdays() -> None:
    draft = parse(
        "Buy gold at the US close on Mondays. Stop 1%, target 2%, risk 500",
        model_case(entry=[CLOSE, MONDAYS], stop="1", target="2", risk=500),
    )
    edited = set_value(draft, "case_1", "entry.1.days", "mon, fri")
    assert edited.cases[0].entry[1]["days"] == ["mon", "fri"]
    assert "Monday or Friday" in lines(edited)[1]
    with pytest.raises(Exception, match="recognise"):
        set_value(draft, "case_1", "entry.1.days", "someday")
    done = confirm_all(edited)
    assert done.ready


# ---- reads back, then backtests -----------------------------------------------------------------


def hourly(n: int, seed: int) -> list[DailyBar]:
    start = datetime(2026, 1, 5, tzinfo=UTC)
    return [
        replace(b, ts=start + timedelta(hours=i))
        for i, b in enumerate(random_walk(n, seed=seed, vol_bps=60))
    ]


def test_an_intraday_rule_confirms_and_backtests_on_hourly_bars() -> None:
    draft = confirm_all(
        parse(
            "Buy gold at the US close on weekdays, leave after 6 hours. Stop 1%, risk 500",
            model_case(
                entry=[CLOSE, {"type": "weekday", "days": ["weekdays"], "tz": "UTC"}],
                stop="1",
                hours=6,
                risk=500,
            ),
        )
    )
    version = confirm_draft(draft, strategy_id="s1")
    assert isinstance(version, StrategyVersion)
    spec = to_spec(draft)
    assert spec["timeframe"] == "1h"
    validate_spec(spec)
    assert version.spec["cases"][0]["time_exit"] == {"after_hours": 6}
    assert json.loads(json.dumps(version.readback)) == version.readback

    report = run_version_backtest(
        version,
        hourly(24 * 40, seed=7),
        replace(HAND_INSTRUMENT, contract_value=Decimal("0.01")),
        now=datetime(2026, 3, 1, tzinfo=UTC),
    )
    assert report.total.trades > 10  # one close a weekday over forty days
    assert any("holidays" in w for w in report.warnings)  # no calendar given: said out loud
    assert report.gate_status in {"passed", "did_not_pass"}
    for trade in report.cases:
        assert trade.avg_hold_days < 1  # six hours, reported as a fraction of a day
