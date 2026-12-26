"""The daily USD/INR reference rate (review R6a). No socket: MockTransport only."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from fortitude_core.config import Settings
from fortitude_core.venues.base import VenueBadResponse, VenueUnavailable
from fortitude_core.venues.factory import open_reference_rates
from fortitude_core.venues.reference.fx import parse_usd_inr

GOOD: dict[str, Any] = {"base": "USD", "date": "2026-11-25", "rates": {"INR": 84.37}}


def test_a_good_answer_is_rupees_per_dollar_with_its_date() -> None:
    rate = parse_usd_inr(GOOD)
    assert rate.rate == Decimal("84.37")
    assert rate.as_of == date(2026, 11, 25)
    assert "2026-11-25" in rate.source_ref


@pytest.mark.parametrize(
    "body",
    [
        [],
        {**GOOD, "base": "EUR"},
        {**GOOD, "amount": 100},
        {"base": "USD", "date": "2026-11-25", "rates": {}},
        {"base": "USD", "date": "not a date", "rates": {"INR": 84}},
        {"base": "USD", "date": "2026-11-25", "rates": {"INR": -1}},
    ],
)
def test_anything_else_is_a_bad_answer(body: Any) -> None:
    with pytest.raises(VenueBadResponse):
        parse_usd_inr(body)


def _settings(feed: str = "fake") -> Settings:
    return Settings(
        {
            "FORTITUDE_ENV": "local",
            "SERVICE_NAME": "engine",
            "DATABASE_URL_SYSTEM": "postgresql+psycopg://fortitude_system:x@localhost/fortitude",
            "MARKET_DATA_FEED": feed,
        }
    )


async def test_the_adapter_reads_through_the_seam_over_a_mock_transport() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=GOOD)

    async with open_reference_rates(_settings(), transport=httpx.MockTransport(handler)) as ref:
        rate = await ref.usd_inr()
    assert rate.rate == Decimal("84.37")
    assert seen[0].url.params["base"] == "USD" and seen[0].url.params["symbols"] == "INR"
    assert "authorization" not in seen[0].headers


async def test_a_server_error_is_unavailable_not_a_bad_answer() -> None:
    transport = httpx.MockTransport(lambda _r: httpx.Response(503))
    async with open_reference_rates(_settings(), transport=transport) as ref:
        with pytest.raises(VenueUnavailable):
            await ref.usd_inr()


async def test_without_the_network_feed_nothing_is_read() -> None:
    async with open_reference_rates(_settings("fake")) as ref:
        with pytest.raises(VenueUnavailable):
            await ref.usd_inr()
