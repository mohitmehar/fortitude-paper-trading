"""The shim is gone, and the names core owns come from core.

``venues_shim.py`` was deleted once ``fortitude_core.venues.base`` landed
(docs/RECONCILE.md item 2). The risk in a delete like that is a silent
re-definition: a second ``OrderBook`` or ``FeedState`` in the engine would type-
check, pass every test, and then disagree with core's the first time an object
crossed the seam. These tests pin the identity rather than the shape, which is
the only way to catch that.
"""

from __future__ import annotations

import fortitude_core.venues.base as core_base
import fortitude_engine.venues as engine_venues

#: Everything core defines and the engine re-exports. Identity, not equality:
#: ``is`` fails for a copy that happens to have the same fields.
RE_EXPORTED = (
    "Candle",
    "CandleSeries",
    "FeedState",
    "FundingRate",
    "MarketHoursProfile",
    "OrderBook",
    "OrderBookLevel",
    "PriceSnapshot",
    "ProductSpec",
    "Resolution",
    "VenueMarketData",
    "VenueName",
)


def test_the_shim_module_no_longer_exists() -> None:
    import importlib

    try:
        importlib.import_module("fortitude_engine.venues_shim")
    except ModuleNotFoundError:
        return
    raise AssertionError(
        "fortitude_engine.venues_shim is importable again. It existed only until "
        "fortitude_core.venues.base landed; two venue vocabularies is the thing "
        "docs/RECONCILE.md item 2 removed."
    )


def test_every_name_core_owns_is_core_s_own_object() -> None:
    for name in RE_EXPORTED:
        assert getattr(engine_venues, name) is getattr(core_base, name), (
            f"fortitude_engine.venues.{name} is not fortitude_core.venues.base.{name}; "
            "a second definition of a seam type disagrees with the first one silently"
        )


def test_the_engine_does_not_shadow_core_s_two_protocol_names() -> None:
    """``Venue`` and the engine's feed are different shapes, so different names.

    Core's ``Venue`` takes prices as keyword arguments and has
    ``close_position``, ``fills`` and ``balance``; the engine's takes a
    ``BracketRequest`` and reads ``VenueFill`` and ``WalletSnapshot`` back.
    Core's ``VenueMarketData`` is async and keyed on symbol; the engine's feed
    is synchronous and keyed on ``instrument_id``. Giving either pair one name
    is what made the shim read as a drop-in replacement when it was not.
    """
    assert not hasattr(engine_venues, "Venue")
    assert engine_venues.OrderVenue is not core_base.Venue
    assert engine_venues.EngineFeed is not core_base.VenueMarketData
    assert engine_venues.VenueMarketData is core_base.VenueMarketData


def test_the_order_side_protocol_still_has_no_credential_anywhere() -> None:
    """The seam's point: no method here could carry a key (CLAUDE.md rule 3)."""
    members = [name for name in dir(engine_venues.OrderVenue) if not name.startswith("_")]
    forbidden = ("key", "secret", "sign", "token", "credential", "passphrase")
    for member in members:
        assert not any(word in member.lower() for word in forbidden), member
