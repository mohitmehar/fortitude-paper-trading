"""Shared builders for the lab tests. Synthetic data only, labelled as such."""

from __future__ import annotations

import copy
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fortitude_worker.lab.models import BacktestResult, CostProfile, DailyBar, InstrumentSpec

T0 = datetime(2024, 1, 1, tzinfo=UTC)

#: Round numbers so a hand calculation is possible: 1 USD = 100 INR, fee 5 bps,
#: no spread and no extra slippage.
HAND_COSTS = CostProfile(usd_inr=Decimal(100), extra_slippage_bps=Decimal(0))
HAND_INSTRUMENT = InstrumentSpec(
    key="TEST",
    symbol="TESTUSD",
    contract_value=Decimal(1),
    taker_fee_rate=Decimal("0.0005"),
    spread_bps=Decimal(0),
)


def bar(i: int, o: str, h: str, low: str, c: str, v: str = "0") -> DailyBar:
    return DailyBar(
        T0 + timedelta(days=i), Decimal(o), Decimal(h), Decimal(low), Decimal(c), Decimal(v)
    )


def flat(i: int, price: str) -> DailyBar:
    return bar(i, price, price, price, price)


def cross_spec(
    *, stop: str = "5", target: str | None = "10", time_after: int | None = None
) -> dict[str, Any]:
    """Long when the close crosses above 105. Hand-checkable on purpose."""
    case: dict[str, Any] = {
        "id": "cross",
        "label": "Buy when price crosses 105",
        "direction": "long",
        "entry": {"all_of": [{"type": "price_level", "op": "crosses_above", "price": "105"}]},
        "stop": {"pct_from_entry": stop},
    }
    if target is not None:
        case["target"] = {"pct_from_entry": target}
    if time_after is not None:
        case["time_exit"] = {"after_days": time_after}
    return {
        "name": "Cross test",
        "version": 1,
        "instrument": "TEST",
        "timeframe": "1d",
        "cases": [case],
    }


def forty_bar_series() -> list[DailyBar]:
    """The hand-built series from the spec's test 1. See test_backtest_hand.py."""
    bars = [flat(i, "100") for i in range(10)]
    bars.append(bar(10, "100", "106", "100", "106"))  # signal at this close
    bars.append(bar(11, "106", "108", "105", "107"))  # entry fills at 106
    bars.append(bar(12, "107", "120", "106", "118"))  # target 116.6 hit
    bars += [flat(i, "118") for i in range(13, 20)]
    bars.append(flat(20, "100"))
    bars.append(bar(21, "100", "106", "100", "106"))  # second signal
    bars.append(bar(22, "106", "106", "90", "95"))  # entry 106, stop 100.7 hit
    bars += [flat(i, "100") for i in range(23, 40)]
    return bars


def with_changed_future(bars: Sequence[DailyBar], from_index: int) -> list[DailyBar]:
    """Same bars up to ``from_index``; everything later is replaced by other prices."""
    out = list(bars[:from_index])
    for i in range(from_index, len(bars)):
        out.append(bar(i, "50", "60", "40", "55"))
    return out


def random_walk(n: int, seed: int, drift_bps: int = 0, vol_bps: int = 150) -> list[DailyBar]:
    """Seeded synthetic daily bars (integer basis-point steps, no float)."""
    rng = random.Random(seed)  # noqa: S311 - synthetic data, not security
    price = Decimal(1000)
    bars: list[DailyBar] = []
    for i in range(n):
        step = Decimal(rng.randint(-vol_bps, vol_bps) + drift_bps) / 10_000
        close = price * (1 + step)
        high = max(price, close) * (1 + Decimal(rng.randint(0, 40)) / 10_000)
        low = min(price, close) * (1 - Decimal(rng.randint(0, 40)) / 10_000)
        bars.append(
            DailyBar(
                T0 + timedelta(days=i),
                price.quantize(Decimal("0.01")),
                high.quantize(Decimal("0.01")),
                low.quantize(Decimal("0.01")),
                close.quantize(Decimal("0.01")),
                Decimal(1000),
            )
        )
        price = close
    return bars


def deep_copy(spec: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(spec)


def synthetic_result(
    pnls: Sequence[int], *, fee_multiplier: str = "1", years_days: int = 1095
) -> BacktestResult:
    """A BacktestResult built straight from per-trade paise, spread evenly over 3 years.

    For the gate's tests, which judge a trade list and do not care how it arose.
    """
    from fortitude_core.money import Paise
    from fortitude_worker.lab.metrics import rebuild
    from fortitude_worker.lab.models import ENGINE_VERSION, RefAccount, Trade

    n = len(pnls)
    trades: list[Trade] = []
    for i, pnl in enumerate(pnls):
        exit_ts = T0 + timedelta(days=int((i + 1) * years_days / (n + 1)))
        trades.append(
            Trade(
                case_id="c",
                side="long",
                entry_ts=exit_ts - timedelta(days=1),
                exit_ts=exit_ts,
                entry_px=Decimal(100),
                exit_px=Decimal(100),
                contracts=1,
                leverage=1,
                fees_usd=Decimal(0),
                gst_usd=Decimal(0),
                funding_usd=Decimal(0),
                slippage_usd=Decimal(0),
                pnl_usd=Decimal(pnl) / 10_000,
                pnl_paise=Paise(pnl),
                fees_paise=Paise(0),
                gst_paise=Paise(0),
                funding_paise=Paise(0),
                slippage_paise=Paise(0),
                worst_paise=Paise(min(pnl, 0)),
                exit_reason="stop",
            )
        )
    return BacktestResult(
        strategy="Synthetic",
        version=1,
        instrument="TEST",
        data_from=T0,
        data_to=T0 + timedelta(days=years_days),
        engine_version=ENGINE_VERSION,
        indicator_version="x",
        data_hash="d" * 8,
        cost_profile=CostProfile(fee_multiplier=Decimal(fee_multiplier)),
        account=RefAccount(),
        trades=tuple(trades),
        metrics=rebuild(trades),
    )
