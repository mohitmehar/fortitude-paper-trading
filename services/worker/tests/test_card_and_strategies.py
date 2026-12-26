"""The card, the two starting strategies and the rule evaluator.

Price data here is synthetic and says so. These tests prove the machinery; they
do not claim either strategy has passed the gate on real prices.
"""

from __future__ import annotations

import copy
from datetime import timedelta
from decimal import Decimal

import pytest

from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.card import FIXED_PAST_LINE, build_card, copy_violations
from fortitude_worker.lab.gate import run_gate
from fortitude_worker.lab.launch import BETA_SLUGS, load_launch_strategies
from fortitude_worker.lab.lifecycle import Status, paper_progress
from fortitude_worker.lab.metrics import rebuild
from fortitude_worker.lab.models import DailyBar, InstrumentSpec
from fortitude_worker.lab.plain import spec_lines
from fortitude_worker.lab.rules import Evaluator, SpecError, validate_spec
from fortitude_worker.lab.testing_data import (
    T0,
    bar,
    cross_spec,
    flat,
    random_walk,
    synthetic_result,
)

NOW = T0 + timedelta(days=1200)
STRATS = load_launch_strategies()
GOLD = InstrumentSpec("GOLD", "XAUUSD", Decimal("0.01"), Decimal("0.0005"))
INDEX = InstrumentSpec(
    "NASDAQ100", "QQQX", Decimal("0.1"), Decimal("0.0005"), spread_bps=Decimal(4)
)


def trending(n: int = 400) -> list[DailyBar]:
    """Rising with regular pullbacks: 5 up days then 1 down day."""
    out: list[DailyBar] = []
    price = Decimal(1000)
    for i in range(n):
        nxt = price * (Decimal("0.985") if i % 6 == 5 else Decimal("1.006"))
        out.append(
            DailyBar(
                T0 + timedelta(days=i),
                price,
                max(price, nxt) * Decimal("1.001"),
                min(price, nxt) * Decimal("0.999"),
                nxt,
            )
        )
        price = nxt
    return out


def test_the_starting_strategies_are_in_the_vocabulary_and_say_what_they_do() -> None:
    assert set(STRATS) == {
        "gold-trend-follower",
        "dip-nasdaq-100",
        "dip-sp-500",
        "gold-trend-quick-exit",
        "gold-ema-trend",
        "gold-hourly-breakout",
        "gold-trend-two-horizons",
        "gold-momentum-30d",
        "apple-pullback-hourly",
        "apple-rsi-dip-hourly",
        "apple-overnight",
    }
    # The beta switch may list only seeded strategies (ADR 0011).
    assert set(STRATS) >= BETA_SLUGS and len(BETA_SLUGS) == 8
    gold = "\n".join(spec_lines(STRATS["gold-trend-follower"]))
    assert "price is above the 100-day average" in gold
    assert "price closes at a new 20-day high" in gold
    assert "Stop 3% below entry" in gold
    assert "Also leave when price is below the 50-day average" in gold
    dip = "\n".join(spec_lines(STRATS["dip-nasdaq-100"]))
    assert "price falls 2% or more in 1 day" in dip
    assert "price is above the 200-day average" in dip
    assert "Take profit 3% above entry" in dip
    assert "Leave after 7 days" in dip
    assert "Stop 2% below entry" in dip
    quick = "\n".join(spec_lines(STRATS["gold-trend-quick-exit"]))
    assert "price closes at a new 20-day high" in quick
    assert "Also leave when price is below the 20-day average" in quick
    ema = "\n".join(spec_lines(STRATS["gold-ema-trend"]))
    assert "price crosses above the 20-day exponential average" in ema
    assert "Also leave when price is below the 50-day exponential average" in ema
    hourly = "\n".join(spec_lines(STRATS["gold-hourly-breakout"]))
    assert STRATS["gold-hourly-breakout"]["timeframe"] == "1h"
    assert "price is above the 200-hour average and price closes at a new 5-day high" in hourly
    assert "Then sell" in hourly and "Stop 3% above entry" in hourly
    # Every launch spec names an idea and a link, never code, and never a person or a
    # firm: names and ideas describe the method (the research doc holds the sources).
    for spec in STRATS.values():
        assert spec["source"]["url"].startswith("https://")
        words = f"{spec['name']} {spec['source']['idea']}".lower()
        for who in (
            "citadel",
            "jane street",
            "hrt",
            "hudson river",
            "aqr",
            "man ahl",
            "two sigma",
            "robeco",
            "turtle",
            "connors",
            "binance",
            "delta",
            "donchian",
            "bollinger",
        ):
            assert who not in words
            assert who not in spec["source"]["url"].lower()


def test_the_gold_strategy_trades_a_trend_and_every_number_rebuilds() -> None:
    result = run_backtest(STRATS["gold-trend-follower"], trending(), GOLD)
    assert result.metrics.trades >= 1
    assert rebuild(result.trades) == result.metrics
    assert all(t.exit_reason in {"stop", "signal", "end_of_data"} for t in result.trades)
    # The same inputs give byte-identical output.
    assert run_backtest(STRATS["gold-trend-follower"], trending(), GOLD) == result


def test_the_dip_strategy_buys_a_two_percent_fall_above_the_200_day_average() -> None:
    bars = [
        bar(
            i,
            str(1000 + i),
            str(1001 + i),
            str(999 + i),
            str(1000 + i),
        )
        for i in range(260)
    ]
    # A 3% one-day fall on day 259's close while the 200-day average is far below.
    last = bars[259]
    bars[259] = bar(259, str(last.open), str(last.high), "1230", "1230")
    bars += [bar(260 + k, "1235", "1240", "1230", "1236") for k in range(10)]
    result = run_backtest(STRATS["dip-nasdaq-100"], bars, INDEX)
    assert result.metrics.trades == 1
    trade = result.trades[0]
    assert trade.entry_ts == bars[260].ts  # filled at the next bar's open
    assert trade.exit_reason in {"target", "time"}


def test_dip_does_not_fire_below_the_200_day_average() -> None:
    bars = [bar(i, str(2000 - i), str(2001 - i), str(1999 - i), str(2000 - i)) for i in range(260)]
    bars[259] = bar(259, "1741", "1741", "1700", "1700")  # a fall, but in a downtrend
    assert run_backtest(STRATS["dip-sp-500"], bars, INDEX).metrics.trades == 0


def test_synthetic_random_walk_runs_end_to_end_through_the_gate() -> None:
    bars = random_walk(1095, seed=7)
    base = run_backtest(STRATS["dip-nasdaq-100"], bars, INDEX)
    stress = run_backtest(STRATS["dip-nasdaq-100"], bars, INDEX, costs=base.cost_profile.stressed())
    gate = run_gate(base, stress, spec_hash="h", now=NOW)
    assert gate.outcome in {"passed", "did_not_pass"}
    assert gate.robustness_lines


def _card(passed: bool):  # type: ignore[no-untyped-def]
    pnls = ([10_000] * 4 + [-10_000]) * 7 + [10_000] if passed else [-5_000] * 40
    base = synthetic_result(pnls)
    gate = run_gate(base, synthetic_result(pnls, fee_multiplier="2"), spec_hash="h", now=NOW)
    return build_card(
        slug="gold-trend-follower",
        spec=STRATS["gold-trend-follower"],
        status=Status.PAPER,
        base=base,
        gate=gate,
        gate_status=gate.outcome,
        computed_at=NOW,
        paper=paper_progress(T0, T0 + timedelta(days=3), signals_fired=0, signals_match=True),
    )


def test_worst_month_and_deepest_fall_come_before_return() -> None:
    card = _card(True)
    keys = [k for k, _ in card.sections]
    assert keys.index("worst_month") < keys.index("deepest_fall") < keys.index("return")
    assert keys.index("return") < keys.index("robustness") < keys.index("costs")
    assert card.section("fixed_line") == (FIXED_PAST_LINE,)
    assert card.section("reference")[0].startswith("On a ₹25,000 account risking ₹500 a trade")


def test_the_paper_card_says_the_forward_check_is_not_finished() -> None:
    card = _card(True)
    assert "Paper, day 4 of 14" in card.section("version_status")[0]
    assert "The 14-day forward check is not finished." in card.section("version_status")
    assert card.switch_on.allowed


def test_card_figures_reproduce_from_the_trade_list() -> None:
    base = synthetic_result(([10_000] * 4 + [-10_000]) * 7 + [10_000])
    m = rebuild(base.trades)
    card = _card(True)
    assert card.section("return")[0] == "Return after fees and funding: +₹2,200"
    assert m.net_pnl_paise == 220_000
    assert card.section("deepest_fall")[0] == "Deepest fall: ₹100"
    assert card.section("worst_month")[0].startswith("Worst month:")


def test_a_failing_strategy_shows_the_failed_test_and_no_switch_on() -> None:
    card = _card(False)
    robustness = card.section("robustness")
    assert robustness[0] == "Did not pass the safety check"
    assert any("Not positive after" in line for line in robustness)
    assert not card.switch_on.allowed
    assert card.switch_on.reason == "This strategy did not pass the safety check."


def test_under_30_trades_shows_the_card_without_switch_on() -> None:
    base = synthetic_result([10_000] * 18)
    gate = run_gate(
        base, synthetic_result([10_000] * 18, fee_multiplier="2"), spec_hash="h", now=NOW
    )
    card = build_card(
        slug="x",
        spec=STRATS["gold-trend-follower"],
        status=Status.LISTED,
        base=base,
        gate=gate,
        gate_status="passed",
        computed_at=NOW,
    )
    assert not card.switch_on.allowed
    assert "Only 18 trades; too few to judge" in card.section("costs")


def test_no_forbidden_words_and_no_venue_names_on_any_card() -> None:
    for passed in (True, False):
        assert copy_violations(_card(passed).all_text()) == []
    assert copy_violations(["The best top pick on Binance"]) == ["best", "top", "Binance"]


# -- the evaluator ----------------------------------------------------------


def _eval(cond: dict, bars: list[DailyBar]) -> Evaluator:  # type: ignore[type-arg]
    spec = cross_spec()
    spec["cases"][0]["entry"] = {"all_of": [cond]}
    return Evaluator(spec, bars)


def test_ma_crossing_needs_a_previous_bar_and_history() -> None:
    bars = [flat(i, "10") for i in range(5)] + [flat(5, "20")]
    cond = {"type": "ma", "kind": "sma", "period": 3, "op": "crosses_above"}
    ev = _eval(cond, bars)
    assert [ev.condition(cond, i) for i in range(6)] == [False] * 5 + [True]


def test_rsi_condition() -> None:
    bars = [flat(i, str(100 - i)) for i in range(20)]  # only falls: RSI 0
    cond = {"type": "rsi", "period": 5, "op": "<", "level": 30}
    ev = _eval(cond, bars)
    assert not ev.condition(cond, 3) and ev.condition(cond, 10)


def test_range_break_uses_only_earlier_bars() -> None:
    bars = [bar(i, "10", "11", "9", "10") for i in range(5)] + [bar(5, "10", "13", "9", "12")]
    cond = {"type": "range_break", "days": 3, "op": "breaks_high"}
    ev = _eval(cond, bars)
    assert ev.condition(cond, 5) and not ev.condition(cond, 4)


def test_a_short_case_stops_above_entry() -> None:
    spec = cross_spec(target=None)
    case = spec["cases"][0]
    case["direction"] = "short"
    case["entry"] = {"all_of": [{"type": "price_level", "op": "crosses_below", "price": "95"}]}
    bars = [flat(i, "100") for i in range(5)] + [bar(5, "100", "100", "94", "94")]
    bars += [bar(6, "94", "94", "94", "94"), bar(7, "94", "100", "93", "99")]  # stop 98.7
    bars += [flat(8 + i, "99") for i in range(3)]
    result = run_backtest(spec, bars, InstrumentSpec("T", "T", Decimal(1), Decimal("0.0005")))
    trade = result.trades[0]
    assert trade.side == "short" and trade.exit_reason == "stop"
    assert trade.exit_px > trade.entry_px


def test_specs_outside_the_vocabulary_are_refused() -> None:
    bad = copy.deepcopy(cross_spec())
    bad["cases"][0]["entry"]["all_of"].append({"type": "astrology", "sign": "leo"})
    with pytest.raises(SpecError):
        validate_spec(bad)
    no_stop = copy.deepcopy(cross_spec())
    del no_stop["cases"][0]["stop"]
    with pytest.raises(SpecError):
        validate_spec(no_stop)
    four = copy.deepcopy(cross_spec())
    four["cases"][0]["entry"]["all_of"] = [four["cases"][0]["entry"]["all_of"][0]] * 4
    with pytest.raises(SpecError):
        validate_spec(four)
    hourly = copy.deepcopy(cross_spec())
    hourly["cases"][0]["entry"]["all_of"] = [
        {"type": "price_change", "window_hours": 5, "op": "<=", "pct": "-1"}
    ]
    with pytest.raises(SpecError, match="whole days"):
        validate_spec(hourly)
