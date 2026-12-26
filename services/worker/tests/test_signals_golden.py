"""The decision logic moved out of ``run_backtest`` (ADR 0015); no result may change.

The digests below were written by the backtester as it stood before the move. The
replay test is the other half: a live run sees one closed bar at a time, and must
decide exactly what the backtest did.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import cache
from typing import Any, ClassVar

import pytest

from fortitude_core.market_hours import MarketHolidays
from fortitude_worker.lab import backtest
from fortitude_worker.lab.backtest import run_backtest
from fortitude_worker.lab.launch import load_launch_strategies
from fortitude_worker.lab.models import DailyBar
from fortitude_worker.lab.rules import Evaluator
from fortitude_worker.lab.signals import Decider, Decision, Held
from fortitude_worker.lab.testing_data import HAND_INSTRUMENT, random_walk

LAUNCH = load_launch_strategies()
HOLIDAYS = MarketHolidays(closed=frozenset({date(2024, 7, 4), date(2024, 11, 28)}))
START = datetime(2024, 1, 1, tzinfo=UTC)
#: Small contracts, so trades are sized rather than skipped as below the minimum.
INSTRUMENT = replace(HAND_INSTRUMENT, contract_value=Decimal("0.001"))
STEP = {"1d": timedelta(days=1), "1h": timedelta(hours=1), "15m": timedelta(minutes=15)}


@cache
def bars_for(timeframe: str) -> tuple[DailyBar, ...]:
    """A seeded walk on this timeframe's own clock."""
    walk = random_walk(1_500, seed=11, drift_bps=3, vol_bps=350 if timeframe == "1d" else 60)
    return tuple(
        DailyBar(START + STEP[timeframe] * i, b.open, b.high, b.low, b.close, b.volume)
        for i, b in enumerate(walk)
    )


def digest(spec: Mapping[str, Any]) -> tuple[int, str]:
    result = run_backtest(spec, bars_for(str(spec["timeframe"])), INSTRUMENT, holidays=HOLIDAYS)
    lines = "\n".join(
        f"{t.case_id}|{t.side}|{t.entry_ts.isoformat()}|{t.exit_ts.isoformat()}|{t.entry_px}|"
        f"{t.exit_px}|{t.contracts}|{t.leverage}|{t.pnl_paise}|{t.exit_reason}"
        for t in result.trades
    )
    text = f"{lines}\nskipped={result.skipped_signals}"
    return len(result.trades), hashlib.sha256(text.encode()).hexdigest()[:16]


GOLDEN: dict[str, tuple[int, str]] = {
    "apple-overnight": (45, "3313532984d4b53f"),
    "apple-pullback-hourly": (9, "e43336e8ab78bcd7"),
    "apple-rsi-dip-hourly": (35, "d630593e1ab7030c"),
    "dip-nasdaq-100": (84, "0a89ee9cb02acb69"),
    "dip-sp-500": (84, "0a89ee9cb02acb69"),
    "gold-ema-trend": (53, "6ff4d5265233e2f6"),
    "gold-hourly-breakout": (15, "b390fab40e731003"),
    "gold-momentum-30d": (86, "73d428378387d02f"),
    "gold-trend-follower": (29, "3dd2f64ae2ecba77"),
    "gold-trend-quick-exit": (30, "a5701fcee4f710d3"),
    "gold-trend-two-horizons": (38, "eb9ebc4a4c327f75"),
}


@pytest.mark.parametrize("slug", sorted(LAUNCH))
def test_backtest_results_did_not_change(slug: str) -> None:
    assert digest(LAUNCH[slug]) == GOLDEN[slug]


class Recording(Decider):
    """Keeps every question the backtest asked, and the answer it was given."""

    log: ClassVar[list[tuple[int, Held | None, Decision]]] = []

    def decide(self, i: int, held: Held | None) -> Decision:
        answer = super().decide(i, held)
        self.log.append((i, held, answer))
        return answer


@pytest.mark.parametrize("slug", sorted(LAUNCH))
def test_replaying_one_bar_at_a_time_matches_the_backtest(
    slug: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh evaluator per bar, over closed bars only, with the latch carried by hand."""
    spec = LAUNCH[slug]
    bars = bars_for(str(spec["timeframe"]))[:400]
    monkeypatch.setattr(Recording, "log", [])
    monkeypatch.setattr(backtest, "Decider", Recording)
    run_backtest(spec, bars, INSTRUMENT, holidays=HOLIDAYS)
    asked = list(Recording.log)

    armed: dict[str, bool] = {}
    for i, held, answer in asked:
        decider = Decider(Evaluator(spec, bars[: i + 1], HOLIDAYS), armed)
        assert decider.decide(i, held) == answer, f"bar {i}"
        armed = decider.armed
    assert len(asked) == len(bars) - 1
    assert any(d.entry for _, _, d in asked), "a replay with no signal proves nothing"


def test_a_run_starts_unarmed_when_the_condition_is_already_true() -> None:
    """Switching on in the middle of a trend waits for the next fresh signal."""
    spec = LAUNCH["gold-ema-trend"]
    ev = Evaluator(spec, bars_for("1d"), HOLIDAYS)
    case = ev.cases[0]
    already = next(i for i in range(100, 1_400) if ev.all_of(case.entry, i))
    decider = Decider(ev)
    decider.arm_from(already)
    assert decider.armed[case.id] is False
    i = already + 1
    while ev.all_of(case.entry, i):
        assert decider.decide(i, None).entry is None
        i += 1
    decider.decide(i, None)
    assert decider.armed[case.id] is True
