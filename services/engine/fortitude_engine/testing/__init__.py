"""Test doubles for the engine: a virtual clock, a fake feed and factories.

``fortitude_core.testing`` is where shared doubles belong, but it holds only the
offline Delta REST/WebSocket double. Everything here is Module 2's own, so it
lives beside the module that needs it and CI never calls the network
(CLAUDE.md, Conventions).

Nothing in this package may be imported by shipped code at runtime — it is
imported by tests and by the replay harness only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fortitude_core.money import Paise
from fortitude_engine.contracts import InstrumentSpec
from fortitude_engine.paper.funding import rate_for_boundary

__all__ = [
    "DEFAULT_BUDGET_PAISE",
    "FIXTURE_MAINTENANCE_MARGIN_FRACTION",
    "START",
    "TEST_USER",
    "FakeClock",
    "FakeFeed",
    "RecordingAudit",
    "book",
    "context_for",
    "draft_for",
    "limits_for",
    "spec_for",
]

FIXTURE_MAINTENANCE_MARGIN_FRACTION = Decimal("0.005")
"""The margin every fixture instrument uses. **A test value, not a default.**

The engine has no default maintenance margin any more: 0019 added
``instruments.maintenance_margin_fraction`` and
:mod:`fortitude_engine.instruments` refuses a null row rather than substituting
one (RECONCILE item 3). This lives in the test helpers so a fixture has a figure
to compute with and no production path can reach it.
"""

START = datetime(2026, 11, 24, 9, 30, tzinfo=UTC)
"""A fixed instant every scenario starts from, so IDs and timestamps repeat."""


_SYMBOL_IDS: dict[str, UUID] = {}


def _id_for(symbol: str) -> UUID:
    """A stable uuid per symbol, so a scenario rebuilt in a test matches itself."""
    if symbol not in _SYMBOL_IDS:
        _SYMBOL_IDS[symbol] = uuid4()
    return _SYMBOL_IDS[symbol]


def spec_for(
    symbol: str,
    *,
    contract_value: Decimal = Decimal("0.01"),
    tick_size: Decimal = Decimal("0.05"),
    min_size_contracts: int = 1,
    maker_fee_rate: Decimal = Decimal("0.0002"),
    taker_fee_rate: Decimal = Decimal("0.0005"),
    max_leverage_venue: Decimal = Decimal(50),
    maintenance_margin_fraction: Decimal = FIXTURE_MAINTENANCE_MARGIN_FRACTION,
    funding_interval_hours: int = 8,
    market_hours_profile: Literal["us_equity", "gold_24x5", "always"] = "always",
    listed: bool = True,
    instrument_id: UUID | None = None,
) -> InstrumentSpec:
    """An ``instruments`` row, with the venue's own figures as defaults."""
    return InstrumentSpec(
        instrument_id=instrument_id or _id_for(symbol),
        symbol=symbol,
        display_name=symbol.title(),
        contract_value=contract_value,
        tick_size=tick_size,
        min_size_contracts=min_size_contracts,
        maker_fee_rate=maker_fee_rate,
        taker_fee_rate=taker_fee_rate,
        max_leverage_venue=max_leverage_venue,
        maintenance_margin_fraction=maintenance_margin_fraction,
        funding_interval_hours=funding_interval_hours,
        market_hours_profile=market_hours_profile,
        listed=listed,
    )


@dataclass
class FakeClock:
    """A virtual clock. Determinism is what makes the replay harness worth having."""

    now: datetime = START

    def utc_now(self) -> datetime:
        return self.now

    def advance(self, seconds: int = 0, *, minutes: int = 0, hours: int = 0) -> datetime:
        self.now = self.now + timedelta(seconds=seconds, minutes=minutes, hours=hours)
        return self.now


def book(
    *,
    bids: list[tuple[str, int]],
    asks: list[tuple[str, int]],
    at: datetime = START,
) -> OrderBookSnapshot:
    """Build a book from ``[(price, size), ...]`` strings, best price first."""
    from fortitude_engine.paper.book import BookLevel, OrderBookSnapshot

    return OrderBookSnapshot(
        bids=tuple(BookLevel(Decimal(price), size) for price, size in bids),
        asks=tuple(BookLevel(Decimal(price), size) for price, size in asks),
        at=at,
    )


@dataclass
class FakeFeed:
    """Books, marks and the FX figure, served from a dict a test writes into.

    The real feed is Module 1's stream. This has the same shape and no network,
    which is the rule for every test in this repo.
    """

    clock: FakeClock = field(default_factory=FakeClock)
    books: dict[UUID, OrderBookSnapshot] = field(default_factory=dict)
    marks: dict[UUID, tuple[Decimal, datetime]] = field(default_factory=dict)
    fx_rate: Decimal | None = Decimal("84")
    funding_rates: dict[UUID, Decimal] = field(default_factory=dict)
    #: ``(window start, rate)`` per instrument, as ``funding_rates`` rows are
    #: stored. Empty means "only the latest is known" (``funding_rates``).
    funding_history: dict[UUID, list[tuple[datetime, Decimal]]] = field(default_factory=dict)

    def set_book(
        self,
        spec: InstrumentSpec,
        *,
        bids: list[tuple[str, int]],
        asks: list[tuple[str, int]],
        at: datetime | None = None,
    ) -> None:
        self.books[spec.instrument_id] = book(bids=bids, asks=asks, at=at or self.clock.utc_now())

    def set_mark(
        self, spec: InstrumentSpec, mark: str | Decimal, *, at: datetime | None = None
    ) -> None:
        self.marks[spec.instrument_id] = (
            Decimal(mark),
            at or self.clock.utc_now(),
        )

    # --- the VenueMarketData shape the venue and the risk engine read --------
    def order_book(self, instrument_id: UUID) -> OrderBookSnapshot | None:
        return self.books.get(instrument_id)

    def mark(self, instrument_id: UUID) -> tuple[Decimal, datetime] | None:
        return self.marks.get(instrument_id)

    def funding_rate(self, instrument_id: UUID) -> Decimal | None:
        return self.funding_rates.get(instrument_id)

    def funding_rate_for(self, instrument_id: UUID, boundary: datetime) -> Decimal | None:
        return rate_for_boundary(
            self.funding_history.get(instrument_id, ()),
            boundary,
            latest=self.funding_rates.get(instrument_id),
        )

    def usd_inr(self) -> Decimal | None:
        return self.fx_rate


@dataclass
class RecordingAudit:
    """An :class:`~fortitude_engine.orders.AuditSink` that keeps the rows.

    The production sink writes through ``fortitude_core.audit.write_audit`` on
    the caller's connection. This one keeps them in a list so a test can assert
    that every transition, every risk check and every STOP wrote one.
    """

    rows: list[dict[str, object]] = field(default_factory=list)

    async def write(
        self,
        *,
        action: str,
        subject_kind: str,
        subject_id: str,
        inputs: object,
        payload: object,
    ) -> None:
        self.rows.append(
            {
                "action": action,
                "subject_kind": subject_kind,
                "subject_id": subject_id,
                "inputs": dict(inputs),  # type: ignore[call-overload]
                "payload": dict(payload),  # type: ignore[call-overload]
            }
        )

    def actions(self) -> list[str]:
        return [str(row["action"]) for row in self.rows]

    def for_subject(self, subject_id: str) -> list[dict[str, object]]:
        return [row for row in self.rows if row["subject_id"] == subject_id]


#: The Rs 25,000 paper account Module 3 opens by default.
DEFAULT_BUDGET_PAISE = 2_500_000

#: One user, so a draft and a context agree about whose trade this is.
TEST_USER = UUID("11111111-1111-4111-8111-111111111111")


def limits_for(**overrides: object) -> Limits:
    """A signed ``risk_limits`` row at the defaults, unless a test tightens one."""
    from fortitude_engine.risk.types import Limits

    base: dict[str, object] = {"budget_paise": Paise(DEFAULT_BUDGET_PAISE)}
    base.update(overrides)
    return Limits(**base)  # type: ignore[arg-type]


def draft_for(spec: InstrumentSpec, **overrides: object) -> IntentDraft:
    """A long gold entry at 2000 with a stop at 1900 and Rs 500 of risk."""
    from fortitude_engine.risk.types import IntentDraft

    base: dict[str, object] = {
        "user_id": TEST_USER,
        "instrument_id": spec.instrument_id,
        "side": "long",
        "order_type": "limit",
        "entry": Decimal("2000"),
        "stop": Decimal("1900"),
        "size_contracts": 5,
        "leverage": Decimal(3),
        "max_loss_paise": Paise(50_000),
        "signal_key": "card:test",
    }
    base.update(overrides)
    return IntentDraft(**base)  # type: ignore[arg-type]


def context_for(spec: InstrumentSpec, **overrides: object) -> RiskContext:
    """A context in which nothing is wrong, so a test can break one thing."""
    from fortitude_engine.risk.types import InstrumentGate, RiskContext

    base: dict[str, object] = {
        "now": START,
        "spec": spec,
        "limits": limits_for(),
        "mark": Decimal("2000"),
        "mark_age_seconds": 1,
        "fx_rate": Decimal("84"),
        "funding_rate": Decimal("0.0001"),
        "equity_paise": Paise(DEFAULT_BUDGET_PAISE),
        "account_equity_paise": Paise(DEFAULT_BUDGET_PAISE),
    }
    base.update(overrides)

    # `market_open` and `instrument_owner` are no longer RiskContext fields:
    # they are computed into an InstrumentGate (RECONCILE item 6). A test that
    # wants a shut market still says `market_open=False`, and this folds it in,
    # so the hundred existing call sites did not have to learn a new shape.
    if "gate" not in base:
        base["gate"] = InstrumentGate(
            market_open=bool(base.pop("market_open", True)),
            instrument_owner=base.pop("instrument_owner", None),  # type: ignore[arg-type]
        )
    else:
        for computed in ("market_open", "instrument_owner"):
            if computed in base:
                raise TypeError(
                    f"context_for was given both `gate` and `{computed}`; the gate "
                    "carries both, so one of them would be silently ignored"
                )

    return RiskContext(**base)  # type: ignore[arg-type]


# Imported late so `contracts` does not depend on `paper` or `risk`.
from fortitude_engine.paper.book import OrderBookSnapshot  # noqa: E402
from fortitude_engine.risk.types import (  # noqa: E402
    IntentDraft,
    Limits,
    RiskContext,
)
