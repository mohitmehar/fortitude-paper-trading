"""Test doubles shared by every service.

``fake_venue.py`` is the offline venue: it satisfies the
:class:`~fortitude_core.venues.base.VenueMarketData` protocol from memory, on a
clock the test controls, so CI never calls the network (CLAUDE.md, Testing).
It is scriptable because every case worth testing is a failure — a dropped
socket, a price going stale then blocked, a renamed symbol, an out-of-order
message, a book too wide to list.

``venue_pack.py`` is the other offline feed, for the callers that cannot be
handed a clock: it writes the sample venue responses back out re-based on
now, as a pack the seam replays with ``MARKET_DATA_FEED=recorded``. That is how
the browser suite runs the whole stack — api, trade service, price pump — with
no network. ``no_network.py`` is what proves it: with it installed, any
connection or name lookup that is not loopback fails loudly.

Before the paper-trading pivot this package held ``fake_delta.py``, which also
verified request signatures so that a signing bug failed in CI rather than on
testnet. There are no signatures and no private paths any more
(``docs/adr/0005-paper-trading-pivot.md``), so the fake answers public
endpoints only — which is all the seam exposes.
"""

from fortitude_core.testing.fake_venue import (
    FakeVenueDown,
    FakeVenueMarketData,
    as_market_data,
    default_specs,
)

__all__ = ["FakeVenueDown", "FakeVenueMarketData", "as_market_data", "default_specs"]
