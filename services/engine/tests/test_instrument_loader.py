"""The maintenance margin comes from the row, and a null row is refused.

RECONCILE item 3. Module 2 hardcoded ``maintenance_margin_fraction = 0.5%`` and
flagged it as the one assumption worth attention, because **every liquidation
price and therefore every risk-check-3 verdict moves with it**. Migration 0019
added ``instruments.maintenance_margin_fraction``; this is the loader that
carries it, and these are its tests.

No database here — ``spec_from_row`` is a pure mapping from a row to an
:class:`~fortitude_engine.contracts.InstrumentSpec`, which is what lets the case
that matters (a null margin) be an ordinary unit test. The ``db``-marked half,
against a real ``instruments`` row, is in ``tests/pg/test_instrument_loader_pg.py``.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_engine.instruments import (
    MissingMaintenanceMargin,
    load_report_from_rows,
    spec_from_row,
)

D = Decimal


def row(**overrides: object) -> dict[str, object]:
    """One ``instruments`` row, as ``select *`` returns it."""
    base: dict[str, object] = {
        "id": uuid4(),
        "symbol": "XAUTUSD",
        "display_name": "Gold",
        "contract_value": D("0.01"),
        "tick_size": D("0.1"),
        "min_size_contracts": 1,
        "maker_fee_rate": D("0.0002"),
        "taker_fee_rate": D("0.0005"),
        "max_leverage_venue": D(20),
        "maintenance_margin_fraction": D("0.004"),
        "funding_interval_hours": 8,
        "market_hours_profile": "gold_24x5",
        "listed": True,
    }
    base.update(overrides)
    return base


def test_the_margin_on_the_spec_is_the_one_on_the_row() -> None:
    spec = spec_from_row(row(maintenance_margin_fraction=D("0.004")))
    assert spec.maintenance_margin_fraction == D("0.004")


def test_a_null_margin_is_refused_rather_than_defaulted() -> None:
    """Fail closed. 0.5% was an Assumption and is not a fallback."""
    with pytest.raises(MissingMaintenanceMargin) as caught:
        spec_from_row(row(maintenance_margin_fraction=None))
    message = str(caught.value)
    assert "XAUTUSD" in message
    # The sentence has to say why there is no default, or the next person adds one.
    assert "liquidation" in message


def test_no_default_margin_constant_survives_anywhere_in_the_engine() -> None:
    """The constant is deleted, not merely unused (RECONCILE item 3)."""
    import fortitude_engine.contracts as contracts

    assert not hasattr(contracts, "DEFAULT_MAINTENANCE_MARGIN_RATE")


def test_a_margin_at_or_above_one_is_refused() -> None:
    """0019's ``CHECK (<= 1)`` is the database's backstop; this is the loader's.

    RECONCILE item 3's own note: ``_fraction`` assumes the venue's figure is a
    percentage and divides by 100. If that is wrong every margin is 100x out,
    and a fraction of 50 rather than 0.005 is what that looks like.
    """
    with pytest.raises(MissingMaintenanceMargin, match="between 0 and 1"):
        spec_from_row(row(maintenance_margin_fraction=D("50")))
    with pytest.raises(MissingMaintenanceMargin, match="between 0 and 1"):
        spec_from_row(row(maintenance_margin_fraction=D(0)))


def test_a_margin_above_a_fifth_of_notional_is_refused_as_a_misread_payload() -> None:
    """A maintenance margin of 25% means 4x is the most anyone could ever hold.

    No venue publishes that for these products, and the CHECK at 1 would let it
    through. A figure that is 100x out by one decimal place lands here.
    """
    with pytest.raises(MissingMaintenanceMargin, match="implausibly large"):
        spec_from_row(row(maintenance_margin_fraction=D("0.4")))


def test_the_unusable_rows_are_reported_rather_than_dropped_in_silence() -> None:
    """One bad instrument must not cost the others their specs.

    Fail closed for entries, open for exits: an instrument with no margin figure
    gets no spec, so no risk context can be assembled for it and no entry can be
    sized — while gold keeps trading. A loader that raised instead would take
    every instrument down, including the exits.
    """
    good, bad = row(symbol="XAUTUSD"), row(symbol="SLVONUSD", maintenance_margin_fraction=None)
    report = load_report_from_rows([good, bad])

    assert set(report.specs) == {good["id"]}
    assert report.unusable[bad["id"]].startswith("SLVONUSD")
    assert report.usable_count == 1


def test_a_null_margin_can_only_reach_an_unlisted_instrument() -> None:
    """Which is why skipping it is safe: check 1 already blocks it as NOT_LISTED.

    ``instruments_listed_needs_margin_fields`` (0019) makes the pair a
    constraint. If a listed row ever arrives with a null margin, the constraint
    has been dropped, and the loader says so instead of shrugging.
    """
    report = load_report_from_rows([row(listed=True, maintenance_margin_fraction=None)])
    assert "listed" in next(iter(report.unusable.values()))
