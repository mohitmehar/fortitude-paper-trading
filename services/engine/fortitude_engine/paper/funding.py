"""Which funding rate a boundary is charged at (review R6b).

``funding_rates`` keys a row on the *start* of its settlement window, and the
row for a window is written while that window is still running (``predicted``)
and again once it has settled. The charge at a boundary ``B`` is for the window
that ends at ``B``, so it is the row with the latest start strictly before
``B``. Reading simply "the newest row", as the venue used to, charged the
*next* window's prediction whenever ingest had already stored it - after any
restart that caught up missed boundaries, and on every boundary that ingest
reached before the venue's poll did.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal

__all__ = ["rate_for_boundary"]


def rate_for_boundary(
    history: Iterable[tuple[datetime, Decimal]],
    boundary: datetime,
    *,
    latest: Decimal | None,
) -> Decimal | None:
    """The rate of the window ending at ``boundary``, else ``latest``.

    ``history`` is ``(window start, rate)`` pairs in any order. With no row
    before the boundary (history not loaded, or too short) the newest known
    rate is still better than skipping the charge, which is what it was before.
    """
    best: tuple[datetime, Decimal] | None = None
    for start, rate in history:
        if start < boundary and (best is None or start > best[0]):
            best = (start, rate)
    return best[1] if best is not None else latest
