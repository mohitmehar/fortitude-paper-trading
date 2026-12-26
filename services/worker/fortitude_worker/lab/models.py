"""The lab's data shapes.

Money rules (R10): USD prices, contract values, fees and rates are ``Decimal``;
rupees are integer paise. There is no ``float`` in this package, and
``tests/test_lab_no_float.py`` fails the build if one appears.

Every item marked (Assumption) is a field with a default here, so the owner
changes it in one place.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final

from fortitude_core.money import MONEY_CONTEXT, Paise

ENGINE_VERSION: Final = "lab-1.0.0"

ZERO: Final = Decimal(0)
ONE: Final = Decimal(1)
HUNDRED: Final = Decimal(100)
MAX_LEVERAGE: Final = 5  # CLAUDE.md rule 2.
FORCED_CLOSE_MULTIPLE: Final = 3  # Spec L1: forced close at least 3x the stop distance away.


def usd_to_paise(usd: Decimal, usd_inr: Decimal) -> Paise:
    """USD to integer paise at the run's recorded rate, half-even, once."""
    paise = MONEY_CONTEXT.multiply(MONEY_CONTEXT.multiply(usd, usd_inr), HUNDRED)
    return Paise(int(paise.to_integral_value(rounding=ROUND_HALF_EVEN)))


@dataclass(frozen=True, slots=True)
class DailyBar:
    """One daily candle. ``ts`` is the open time, UTC."""

    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class FundingPoint:
    """A settled funding rate: a fraction of notional, positive means longs paid."""

    ts: datetime
    rate: Decimal


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    """What the backtester needs from the ``instruments`` row."""

    key: str
    symbol: str
    contract_value: Decimal  # underlying units per contract
    taker_fee_rate: Decimal  # a fraction, 0.0005 = 5 bps
    funding_interval_hours: int = 8
    spread_bps: Decimal = Decimal(2)  # last measured spread
    max_leverage: int = MAX_LEVERAGE


@dataclass(frozen=True, slots=True)
class CostProfile:
    """Every cost, and the rate that turns dollars into rupees (L1)."""

    name: str = "base"
    usd_inr: Decimal = Decimal("83.50")
    gst_pct: Decimal = Decimal(18)  # (Assumption) confirm against the fee schedule
    extra_slippage_bps: Decimal = Decimal(1)  # (Assumption) half spread + 1 bp per side
    slippage_floor_multiple: Decimal = ONE  # 2 for stock perps until paper fills say otherwise
    # (Assumption) median historical rate per interval, used only where there is
    # no recorded funding for the hours held. Labelled "estimated" on the trade.
    estimated_funding_rate: Decimal = ZERO
    fee_multiplier: Decimal = ONE
    funding_multiplier: Decimal = ONE
    slippage_multiplier: Decimal = ONE
    maintenance_margin_rate: Decimal = Decimal("0.005")  # (Assumption)

    def stressed(self, multiple: Decimal = Decimal(2)) -> CostProfile:
        """The "2x costs" profile: fees, funding and slippage all multiplied."""
        return replace(
            self,
            name=f"{multiple.normalize():f}x",
            fee_multiplier=self.fee_multiplier * multiple,
            funding_multiplier=self.funding_multiplier * multiple,
            slippage_multiplier=self.slippage_multiplier * multiple,
        )

    def as_json(self) -> dict[str, str]:
        return {
            "name": self.name,
            "usd_inr": str(self.usd_inr),
            "gst_pct": str(self.gst_pct),
            "extra_slippage_bps": str(self.extra_slippage_bps),
            "slippage_floor_multiple": str(self.slippage_floor_multiple),
            "estimated_funding_rate": str(self.estimated_funding_rate),
            "fee_multiplier": str(self.fee_multiplier),
            "funding_multiplier": str(self.funding_multiplier),
            "slippage_multiplier": str(self.slippage_multiplier),
            "maintenance_margin_rate": str(self.maintenance_margin_rate),
        }


@dataclass(frozen=True, slots=True)
class RefAccount:
    """The reference account on every card: Rs 25,000, risking Rs 500 a trade."""

    budget_paise: int = 2_500_000
    risk_per_trade_paise: int = 50_000


@dataclass(frozen=True, slots=True)
class Trade:
    """One round trip. Everything on a card rebuilds from a list of these."""

    case_id: str
    side: str  # "long" | "short"
    entry_ts: datetime
    exit_ts: datetime
    entry_px: Decimal  # fill, slippage included
    exit_px: Decimal
    contracts: int
    leverage: int
    fees_usd: Decimal  # entry + exit exchange fee
    gst_usd: Decimal
    funding_usd: Decimal  # positive = paid by the trader
    slippage_usd: Decimal  # already inside the fills; shown, never subtracted twice
    pnl_usd: Decimal  # net of fees, GST and funding
    pnl_paise: Paise
    fees_paise: Paise
    gst_paise: Paise
    funding_paise: Paise
    slippage_paise: Paise
    worst_paise: Paise  # lowest unrealised P&L reached while open (<= 0 or the exit)
    exit_reason: str
    funding_estimated: bool = False


@dataclass(frozen=True, slots=True)
class Metrics:
    """Every field is derived from the trade list by ``metrics.rebuild``."""

    trades: int
    wins: int
    net_pnl_paise: Paise
    worst_month_paise: Paise
    worst_month: str  # "YYYY-MM", or "" when there are no trades
    deepest_fall_paise: Paise  # peak to trough, magnitude, >= 0
    fees_paise: Paise  # exchange fee plus GST
    funding_paise: Paise
    slippage_paise: Paise


@dataclass(frozen=True, slots=True)
class BacktestResult:
    strategy: str
    version: int
    instrument: str
    data_from: datetime
    data_to: datetime
    engine_version: str
    indicator_version: str
    data_hash: str
    cost_profile: CostProfile
    account: RefAccount
    trades: tuple[Trade, ...]
    metrics: Metrics
    skipped_signals: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)
