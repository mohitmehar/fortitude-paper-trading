"""Venue adapters. The only place in the codebase that may speak to a venue.

``base.py`` holds the seam: :class:`~fortitude_core.venues.base.VenueMarketData`
for public prices, books, candles, funding and product specs, and
:class:`~fortitude_core.venues.base.Venue` for the order side. Everything else
depends on those protocols, never on a concrete adapter.

Subpackages:

- ``delta/`` — the venue's **public** REST and WebSocket endpoints. Market data
  only. Before the paper-trading pivot there was a third protocol here,
  ``VenueTrading``, implemented in ``services/signer`` because it needed a key.
  There is no key and no signer: see ``docs/adr/0005-paper-trading-pivot.md``.
- ``binance/`` — deep history and the backup chart feed. Never prices a paper
  fill, which ``.importlinter`` enforces against ``fortitude_engine.paper``.

Three rules this package exists to keep, each enforced rather than intended:

1. **Nothing outside here imports a concrete adapter** or holds an httpx or
   websockets client for a venue (``.importlinter``).
2. **Nothing anywhere names a private endpoint, a signing header or a KMS
   decrypt** — including this package, which reads public endpoints only
   (``scripts/check_no_order_calls.sh``).
3. **CI never calls the network.** The adapters' tests run against recorded
   fixtures, and ``fortitude_core.testing.fake_venue`` is substitutable for
   the real thing. A test that would need the network is marked and skipped
   with a reason.
"""

from fortitude_core.venues.base import (
    Candle,
    CandleSeries,
    FeedState,
    FundingRate,
    MarketHoursProfile,
    OrderBook,
    OrderBookLevel,
    PriceSnapshot,
    ProductSpec,
    Resolution,
    Venue,
    VenueBadResponse,
    VenueError,
    VenueMarketData,
    VenueName,
    VenueRateLimited,
    VenueUnavailable,
)

__all__ = [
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
    "Venue",
    "VenueBadResponse",
    "VenueError",
    "VenueMarketData",
    "VenueName",
    "VenueRateLimited",
    "VenueUnavailable",
]
