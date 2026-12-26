"""The daily USD/INR reference rate, from the ECB's published reference rates.

Why this exists (review R6a, 26 Nov 2026): the venue lists no USD/INR product
(checked live, 12 Nov 2026), so every rupee figure ran on a constant of 90
(``USD_INR_FIXED_RATE``). The ECB publishes euro reference rates every working
day around 16:00 CET, free and with no key, and USD/INR is the INR/EUR rate
over the USD/EUR rate. We read them through Frankfurter (an open-source,
keyless front end to the same ECB series), which returns the cross directly.

Reuse: the ECB permits reuse of its reference rates with the source named.
Internal docs name it; user copy never names a provider.

This is reference data, not a market price: a once-a-day figure, never used to
price a fill, and the caller keeps the configured constant as the fallback when
it cannot be read.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from fortitude_core.venues.base import ReferenceRate, VenueBadResponse, VenueUnavailable

__all__ = ["FrankfurterRates", "parse_usd_inr"]


def parse_usd_inr(body: Any) -> ReferenceRate:
    """One Frankfurter ``latest`` answer into a rate, or :class:`VenueBadResponse`.

    The base must be USD and the amount, if present, 1: a rate for 100 dollars
    read as a rate for one would be wrong by a factor nobody would notice.
    """
    if not isinstance(body, dict):
        raise VenueBadResponse("reference rate: not a JSON object")
    if body.get("base") != "USD":
        raise VenueBadResponse(f"reference rate: base is {body.get('base')!r}, not USD")
    try:
        amount = Decimal(str(body.get("amount", 1)))
        rate = Decimal(str(body["rates"]["INR"]))
        as_of = date.fromisoformat(str(body["date"]))
    except (KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise VenueBadResponse(
            f"reference rate: unusable answer ({type(error).__name__})"
        ) from error
    if amount != 1:
        raise VenueBadResponse(f"reference rate: amount is {amount}, not 1")
    if not rate.is_finite() or rate <= 0:
        raise VenueBadResponse("reference rate: not a positive number")
    return ReferenceRate(rate=rate, as_of=as_of, source_ref=f"ECB reference rate of {as_of}")


class FrankfurterRates:
    """Satisfies :class:`~fortitude_core.venues.base.ReferenceRates`.

    The client is injected, as for the venue adapter, so tests hand it an
    ``httpx.MockTransport`` and never open a socket (CI never calls the network).
    """

    def __init__(self, client: httpx.AsyncClient, *, path: str) -> None:
        self._client = client
        self._path = path

    async def usd_inr(self) -> ReferenceRate:
        try:
            response = await self._client.get(self._path, params={"base": "USD", "symbols": "INR"})
        except httpx.HTTPError as error:
            raise VenueUnavailable(f"reference rate: {type(error).__name__}") from error
        if response.status_code >= 500 or response.status_code == 429:
            raise VenueUnavailable(f"reference rate: HTTP {response.status_code}")
        if response.status_code != 200:
            raise VenueBadResponse(f"reference rate: HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as error:
            raise VenueBadResponse("reference rate: not JSON") from error
        return parse_usd_inr(body)
