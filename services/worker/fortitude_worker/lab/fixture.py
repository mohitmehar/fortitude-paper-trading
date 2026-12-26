"""A deterministic, seeded daily-candle series the desk can run against. **A FIXTURE.**

Nothing here is a market price. These bars are produced by a seeded random
generator so that the backtester, the robustness gate and the listing lifecycle
can be exercised end to end on a machine that has no market data and no
network (CI blocks sockets). Every figure computed from them says so: the
summary and the gate result carry ``data_source = "fixture"`` and the warning
:data:`FIXTURE_WARNING`, and the desk refuses to use them when
``FORTITUDE_ENV`` is ``prod``.

**The generator has structure on purpose.** A pure coin-flip series would fail
every gate, and a gate that nothing can pass proves nothing about the code
that handles a pass. So:

* ``GOLD`` has persistent drift regimes (a run of up days is likelier to be
  followed by more), which is the kind of path a trend-follower reads.
* ``NASDAQ100`` and ``SP500`` drift upward and bounce after a sharp one-day
  fall, which is the kind of path buy-the-dip reads.

Passing the gate on these bars therefore shows the *pipeline* works. It says
nothing about whether either idea earns money in the real market.

Everything is integer basis points and ``Decimal``; ``random.Random(seed)`` with
``randint`` only, so the same seed gives the same bars on every machine. The
spec constants (contract values, fee) are (Assumption) placeholders for the
venue's product data, which the database holds once ingest runs.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final

from fortitude_worker.lab.models import DailyBar, FundingPoint, InstrumentSpec

FIXTURE_WARNING: Final = "seeded test data, not market prices"
DATA_SOURCE_FIXTURE: Final = "fixture"

FIXTURE_START: Final = datetime(2016, 1, 1, tzinfo=UTC)
#: Ten years of calendar days: perps trade every day, and 30 trades needs a long run.
FIXTURE_DAYS: Final = 3_650
FIXTURE_SEEDS: Final[dict[str, int]] = {"GOLD": 7_001, "NASDAQ100": 7_002, "SP500": 7_003}

_START_PRICE: Final[dict[str, Decimal]] = {
    "GOLD": Decimal(1_100),
    "NASDAQ100": Decimal(4_300),
    "SP500": Decimal(2_000),
}

#: (Assumption) placeholders; the real values come from ``instruments``.
FIXTURE_INSTRUMENTS: Final[dict[str, InstrumentSpec]] = {
    "GOLD": InstrumentSpec(
        key="GOLD",
        symbol="XAUTUSD",
        contract_value=Decimal("0.001"),
        taker_fee_rate=Decimal("0.0005"),
    ),
    "NASDAQ100": InstrumentSpec(
        key="NASDAQ100",
        symbol="QQQBUSD",
        contract_value=Decimal("0.001"),
        taker_fee_rate=Decimal("0.0005"),
    ),
    "SP500": InstrumentSpec(
        key="SP500",
        symbol="SPYBUSD",
        contract_value=Decimal("0.001"),
        taker_fee_rate=Decimal("0.0005"),
    ),
}


class NoFixture(KeyError):
    """No fixture series exists for this instrument key."""


def _bell(rng: random.Random, width: int) -> int:
    """A roughly bell-shaped integer in about ``[-width, width]`` (sum of three draws)."""
    third = max(1, width // 3)
    return sum(rng.randint(-third, third) for _ in range(3))


def fixture_bars(key: str, *, days: int = FIXTURE_DAYS) -> list[DailyBar]:
    """The seeded daily bars for one instrument key. Same arguments, same bars."""
    if key not in FIXTURE_SEEDS:
        raise NoFixture(key)
    rng = random.Random(FIXTURE_SEEDS[key])  # noqa: S311 - a fixture, not security
    trending = key == "GOLD"
    price = _START_PRICE[key]
    drift = 0
    regime_left = 0
    last_step = 0
    rebound = 0
    bars: list[DailyBar] = []
    for i in range(days):
        if trending:
            if regime_left == 0:
                drift = rng.randint(-6, 14)
                regime_left = rng.randint(40, 140)
            regime_left -= 1
            step = drift + _bell(rng, 110) + last_step // 6
        else:
            step = 4 + _bell(rng, 360)
            if rebound > 0:
                step += 28
                rebound -= 1
            elif last_step <= -200:
                rebound = 3
        last_step = step
        open_ = price
        close = open_ * (1 + Decimal(step) / 10_000)
        high = max(open_, close) * (1 + Decimal(rng.randint(0, 45)) / 10_000)
        low = min(open_, close) * (1 - Decimal(rng.randint(0, 45)) / 10_000)
        bars.append(
            DailyBar(
                FIXTURE_START + timedelta(days=i),
                open_.quantize(Decimal("0.01")),
                high.quantize(Decimal("0.01")),
                low.quantize(Decimal("0.01")),
                close.quantize(Decimal("0.01")),
                Decimal(0),
            )
        )
        price = close.quantize(Decimal("0.01"))  # the next open is the printed close
    return bars


def fixture_inputs(key: str) -> tuple[list[DailyBar], list[FundingPoint], InstrumentSpec]:
    """Same shape as ``PgDeskStore.inputs``: bars, funding (none), instrument."""
    if key not in FIXTURE_INSTRUMENTS:
        raise NoFixture(key)
    return fixture_bars(key), [], FIXTURE_INSTRUMENTS[key]
